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

The phases are `PLANNED`, `DISPATCHED`, and `RECEIVED`. A caller writes the
dispatch marker at its defined Task-execution handoff. In the owner-mediated
Codex path, the adapter performs setup RPCs, including `thread/start`, before
the marker is written at the `turn/start` handoff. Thus `PLANNED` proves only
that this Task-turn handoff was not recorded; it does not prove that the adapter
did not run or that the provider received no setup request. The marker records
ordering only; it does not prove a model started or an action occurred.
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

## Live action journal (store format 2, M2-03a)

Status: implemented and tested against the offline stores and the fake Codex app-server only; the
product runner that uses it (M2-03d) and the restart copy into the Run bundle do not exist yet.
Design: decision D3 of [M2 integration design](M2_INTEGRATION_DESIGN.md).

- **Plan field.** `ProviderInvocationPlan.live_actions` is `"NONE"` (default) or
  `"PROVIDER_REQUESTED"` (the provider may request approvals in-turn). It is omitted from every
  serialization while `NONE`, so plan JSON, receipt fingerprints and stored rows of earlier plans
  stay byte-identical; `tests/unit/test_live_action_journal.py` pins plan JSON, its SHA-256 and a
  receipt fingerprint produced by develop 3e4b049, before the field existed.
- **Store format.** `SQLiteProviderInvocationStore(path, execution_store, format_version=1|2)`.
  Version 1 (default) is the unchanged fixture-run format. Version 2 adds the table
  `invocation_live_actions` and two triggers that abort every UPDATE and DELETE on it, so the
  journal is append-only. The versions are mutually exclusive: an opener of one refuses a database
  of the other (`UnsupportedStorageFormat`, application id, `user_version`, metadata and the exact
  schema are all checked) and nothing is migrated; product runs always start fresh version-2
  stores. A version-1 store refuses to register a `PROVIDER_REQUESTED` plan.
- **Rows.** Per invocation, contiguous `sequence` from 1; `kind` is `INTENT` (the intent JSON,
  written when the adapter creates the intent, before any decision) or `DECISION` (decision
  source `AUTHORIZER` or `ADAPTER_DECLINED`, decision `ALLOW`/`DENY`, reason, and the answer
  committed just before it was sent, plus the recorded time of the row). `record_live_intent` and
  `record_live_decision` append inside one `BEGIN IMMEDIATE` transaction and return only after the
  commit. Exact replays return the existing row; a different intent or decision for the same
  action ID conflicts. Rows are accepted only for a `PROVIDER_REQUESTED` plan, after the dispatch
  marker and before the receipt; the journal is closed once the response is retained. Journaled
  intents must carry the request binding and not reuse a planned action ID.
- **Crash windows.** An `INTENT` row without a `DECISION`, or a `DECISION` whose answer never
  reached the provider (crash between commit and answer), leaves the effect UNKNOWN; with no
  receipt the invocation stays `DISPATCHED`. An intent whose journal write failed is declined by
  the adapter and is not part of the response. A failed `DECISION` write also makes the adapter
  send the decline, leaving only the `INTENT` row.
- **Receipt validation stays pure.** `validate_response_actions(plan, actions, live_entries)` takes
  the journal rows explicitly. A response action is accepted only when it equals a planned intent
  or a journaled live intent of the same invocation exactly, and live actions must appear in journal
  sequence order; journal rows for a `NONE` plan, sequence gaps, duplicate intents, decisions
  without an intent and a second decision are rejected. The `ProviderInvocationReceipt` model
  itself is unchanged for `NONE` plans and, for `PROVIDER_REQUESTED` plans, only tolerates
  non-planned actions structurally; the journal check is the authority. `record_response` reads
  the invocation's rows in the same transaction and calls the function (a violation is
  `InvocationStoreConflict`). Every load also re-verifies the stored receipt against the journal
  and reports a contradiction as `StorageCorruptionError`.
- **Reads.** `get_live_actions(key)` and `get_live_actions_for_attempt(scope, attempt_id)` (the
  `LiveActionHistory` port) return the rows in sequence order.
- **Adapter hook.** `InvocationActionJournal(store, key)` implements the provider-side
  `ActionJournal` protocol (see [Codex adapter](CODEX_ADAPTER.md)) by running each store call in
  a worker thread.
- **Run-bundle check.** `project_terminal_run(..., live_actions=<LiveActionHistory>)` and
  `is_terminal_projection_fixed_point(bundle, invocation, live_entries)` accept journaled live
  actions on the same terms: a response action must be planned or journaled (exact, in order) and
  also present in the Run bundle. A `PROVIDER_REQUESTED` invocation without the journal port is
  ineligible. Plans without live actions never read the journal. Writing journal rows into the
  Run bundle (write order journal, receipt, bundle) and the restart reconciliation of missing rows
  belong to the product runner (M2-03d); other consumers of retained receipts (closure,
  publication, observation audit) are not yet taught about live actions and fail closed on them.

## Product recovery storage (format 4)

Format 4 is the explicit Product-only schema extension. Ordinary
`SQLiteProviderInvocationStore(..., format_version=4)` construction creates or validates a fresh
format-4 database; it never upgrades a v3 database. `migrate_provider_invocation_store_v3_to_v4`
is the standalone, atomic migration. Product resource opening preflights every pinned resource
before migration, applies the existing v2-to-v3 migration when required, re-preflights the
invocation database, applies v3-to-v4, and re-preflights again. A failed second stage leaves a
valid v3 intermediate for a later open to retry.

`generation_capsules` stores bounded opaque ASCII bytes under `(runtime_id, generation)` and
computes the SHA-256 digest. Exact retries are idempotent; different bytes for the same key
conflict. Reads verify key, payload bound, ASCII and digest. Provider parsing stays out of the
state package: Codex `store_recovery_capsule` and `load_recovery_capsule` validate canonical v1
capsules and their Runtime/generation key, and reads can also check the digest retained by a future
owner binding. An orphan capsule grants no owner or dispatch authority.

The migration also creates the complete immutable format-4 `provider_process_uses` and
`provider_process_use_events` tables with capsule binding, foreign keys, indexes and update/delete
triggers. Their canonical intent/event payloads are bounded to 1 MiB. A task intent payload must
retain its purpose and exact Project/Task/Run/Attempt key; a quota observation uses a separate
purpose and observation identity. An observed event must retain `InvocationID` and `ControlGroup`
or a separately reviewed equivalent. The provider-neutral `ProcessUseJournalStore` API validates
canonical bounded JSON objects, computes payload digests, retains exact intent retries, enforces
the reviewed event transition sequence, and reads complete records through bounded keyset pages.
The generic store preserves payloads opaquely. The separate Codex process-use payload module
validates strict Task Attempt versus quota-observation intent fields, exact parent/capsule identity,
profile and Project membership, and OBSERVED manager/Description/InvocationID/ControlGroup fields.
It does not accept typed `PROVEN_EMPTY` evidence, bind owner ClaimStart, dispatch, or recover
processes.
The v3-to-v4 migration validates every invocation, receipt/session binding, live-action chronology
and foreign key before and after migration, while preserving all prior invocation and action row
bytes. See the [process-boundary protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md).
