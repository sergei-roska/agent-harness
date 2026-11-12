# M2-R1 Attempt account binding protocol

Status: independently reviewed design prerequisite for M2-R1, 2026-11-10. This contract is not
implemented end to end. A separately reviewed standalone model validates the structural evidence
and its exact Attempt, Run and snapshot context, but is not attached to Attempts or storage. It does not prove live provider identity, authorize a
model turn, or establish live-provider safety. Storage migration and launch enforcement remain
separate gates. See [MASTER_PLAN section 274](MASTER_PLAN.md#274-m2-r1-standalone-attempt-account-binding-model-2026-11-10).
Context validation is recorded in [section 277](MASTER_PLAN.md#277-m2-r1-attempt-account-binding-context-validation-2026-11-10).

## Current code facts

`Selection` currently contains only the selected Agent and `QuotaReading`
(`core/product_runner_types.py`). `account_key()` chooses, in order, the mutable Catalog
`account_id_sha256`, the snapshot Profile `shared_quota_id`, then `profile_id`
(`core/product_runner_select.py:42-51`). `profile_matches_snapshot()` compares the immutable
`AccountProfile` value only. It does not compare `CatalogProfile.settings_revision`,
`account_id_sha256`, `enabled`, or `allow_credit_use`. The selector does not reject a provider
observed account hash that differs from the Catalog hash.

The quota reading has an optional `account_id_sha256` and a `QuotaObservation` with source,
reference and observation time. Codex currently derives that hash from `accountId` in the
`account/rateLimits/read` response (`providers/codex/quota.py:405-442,907-969`). The Codex
execution adapter calls `account/read`, verifies that an authenticated ChatGPT account exists, and
checks billing guardrails, but does not compare a current account identity with the quota reading
or Attempt before `thread/start` or `turn/start` (`providers/codex/adapter.py:1112-1124,
1224-1255,1294-1323,1390-1443`). Whether the adapter can obtain a stable comparable identity at
both launch boundaries remains unverified.

`ProductRunner._start_attempt()` currently moves a Task from `WAITING_FOR_QUOTA` to `RUNNING`,
constructs a PENDING Attempt with `with_attempt()`, writes the Run bundle, and only then registers
the invocation (`core/product_runner.py:2876-2918`). The ExecutionStore write receipt contains the
exact committed bundle and is validated by `_write_bundle()` (`core/product_runner.py:3922-3932`).
The Attempt has no account-binding field. ExecutionStore v1 uses immutable, revisioned JSON
receipts in `state/sqlite_execution.py`; its database schema has no migration path and open rejects
foreign, newer, or incompatible versions. Product Runtime pins that store version in
`runtime/product_resources.py` and includes it in the fixed resource manifest. Contract models use
`extra="forbid"` and schema version 1; old consumers cannot parse an added serialized field.

## Proposed persisted schema

Note 2026-11-12: the binding model below is unchanged, but for R1 it is persisted as a row of the
same-file companion table `attempt_bindings`, written in the same transaction as the bundle
revision that first contains the Attempt, not as an optional `AttemptRecord` field. See the
proposed [ExecutionStore v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md), pending independent review.

Add an optional, omitted-when-absent `account_binding: AttemptAccountBinding | None` to
`AttemptRecord`. A nested binding is required for every newly created PRODUCT Attempt. Absence is
permitted only when decoding legacy Attempts and fixture-only data. It is never permission to infer
an identity or to fill historical facts later.

`AttemptAccountBinding` is immutable and has these exact fields:

| Field | Contract |
| --- | --- |
| `scope` | Full `RunScope` with Project, Task and Run IDs. |
| `snapshot_id`, `snapshot_sha256` | Exact effective snapshot identity; the digest uses the existing `snapshot_sha256(snapshot)` function. |
| `step_id`, `attempt_id`, `agent_id`, `provider_id`, `profile_id` | Exact selected Attempt lineage. |
| `profile_revision` | The selected pinned `AccountProfile.revision`. |
| `catalog_settings_revision` | The exact `CatalogProfile.settings_revision` read before selection and revalidated after observation. |
| `catalog_bucket_kind` | `CATALOG_ACCOUNT_HASH`, `SNAPSHOT_SHARED_QUOTA_ID`, or `PROFILE_ID_FALLBACK`, following the selector's current precedence. |
| `catalog_account_id_sha256` | The Catalog hash only for `CATALOG_ACCOUNT_HASH`; otherwise null. |
| `shared_quota_id` | The pinned Profile value only for `SNAPSHOT_SHARED_QUOTA_ID`; otherwise null. |
| `observed_account_id_sha256` | The hash returned by the read-only quota observation, or null when the provider did not report it. |
| `identity_status` | `MATCHED`, `OBSERVED_ONLY`, `CONFIGURED_ONLY`, or `UNAVAILABLE`. |
| `observation_evidence` | The quota observation's exact `quota_evidence` `ProviderObservationEvidence`, subject to the allowlist below. Null only when no identity observation exists. |
| `bound_at` | Aware UTC time when the runner formed the binding, no earlier than `observation_evidence.observed_at`. |

Model validation requires the duplicated lineage fields to equal their enclosing Attempt and
ExecutionBundle: exact scope, snapshot, step, agent, provider, profile, and profile revision.
`snapshot_sha256` must match the bundled effective snapshot. `catalog_settings_revision` is a
positive integer, never a snapshot revision. Bucket fields are mutually exclusive and must match
the declared `catalog_bucket_kind`. Digests are exactly 64 lowercase hexadecimal characters;
opaque IDs use the existing strict `OpaqueId` contract. Timestamps are aware UTC. Unknown fields,
extra bucket fields, malformed hashes and inconsistent evidence are rejected.

The canonical selector bucket is represented as a tagged pair, never as an untagged concatenated
string:

- `("CATALOG_ACCOUNT_HASH", catalog_account_id_sha256)` when the Catalog hash is set;
- `("SNAPSHOT_SHARED_QUOTA_ID", shared_quota_id)` when there is no Catalog hash and the pinned
  Profile has a shared quota ID;
- `("PROFILE_ID_FALLBACK", profile_id)` otherwise.

If a provider hash is observed, it is stored separately and used to identify actual equal account
hashes across Profiles. A configured Catalog hash that differs from the provider hash is a binding
mismatch and selection is refused. A configured `shared_quota_id` is an explicit grouping claim:
Profiles with the same value are conservatively grouped, but the value is not proof of provider
identity. A `PROFILE_ID_FALLBACK` is only a local selector key; it does not prove that two different
Profile IDs use different accounts. Missing provider hashes therefore never establish that two
Profiles are distinct.

`identity_status` is evidence state, not permission. `MATCHED` means both Catalog and provider
hashes are present and equal. `OBSERVED_ONLY` means a provider hash is present while Catalog has no
hash. `CONFIGURED_ONLY` means Catalog has a hash but the quota observer did not return one.
`UNAVAILABLE` means neither hash is present. `CONFIGURED_ONLY` and `UNAVAILABLE` may be retained as
honest evidence for diagnosis, but do not support cross-Profile failover. Until a provider-side
launch identity check is implemented and verified, they cannot authorize a live Codex turn.

For this first binding contract, retain `quota_evidence` only when its source/reference pair is
exactly `READ_ONLY_SNAPSHOT` / `codex app-server account/rateLimits/read 0.166.0` or the test-only
pair `TEST_FIXTURE` / `runner test observation`. References must be ASCII and at most 128 bytes;
the existing model's unbounded reference is not itself a sanitization guarantee. `TEST_FIXTURE`
also requires its existing `test_only` flag and cannot authorize a live provider. Other sources,
references, and provider versions are unsupported for this binding until an independently reviewed
allowlist extension; refuse them instead of copying arbitrary provider text. No new model probe is
authorized by this contract.

## Capture and write boundary

Form the binding from the exact `Selection` that is passed to `_start_attempt()`:

1. Read the live `CatalogProfile` and its positive `settings_revision`. Require its `profile` to
   equal the pinned snapshot Profile and recheck enabled state, credit restriction, Role/Agent
   restrictions, and other live admission facts.
2. Record the selector bucket claim using the stated precedence, then obtain the read-only quota
   observation. Do not start a provider model turn as an identity probe.
3. Re-read the `CatalogProfile` after the observation. Require identical settings revision,
   profile, account hash, enabled state, and credit restriction. A revision or value change means
   selection is stale; discard it and do not start an Attempt from that reading.
4. Require known `AVAILABLE` quota and `SUBSCRIPTION_INCLUDED` billing under current D8 policy.
   If the provider hash conflicts with the Catalog hash, fail closed. Preserve a missing provider
   hash as null and an explicit `identity_status`; never synthesize one from Profile ID,
   `shared_quota_id`, email, plan, or other account data.
5. Create `AttemptAccountBinding` with exact Run/Step/Attempt/Profile and snapshot identity. Pass it
   into `with_attempt()` so the first PENDING Attempt write contains the complete immutable
   binding. The binding must be in the first ExecutionStore CAS before invocation registration,
   owner handoff, or provider dispatch.
6. Validate the returned `ExecutionWriteReceipt` against the exact request and require its stored
   Run revision and binding to match. Before invocation registration, read the current Run bundle
   and verify that it still contains the same binding at that committed revision. A changed head,
   absent binding, or mismatch is a conflict and prevents dispatch.

The Run CAS atomically retains the PENDING Attempt and binding. There is no transaction with the
Catalog, TaskStore, invocation store, owner process-use journal or provider process. A crash before
the CAS leaves no Attempt and no provider dispatch. A crash after CAS but before invocation
registration is reconciled as an undispatched PENDING Attempt; it must not be retrofitted or
silently rebound. A lost write acknowledgment is resolved by exact `write_id`, revision and binding
readback. Invocation registration and owner handoff must carry or authenticate the exact binding
digest so a child cannot substitute another Attempt/profile identity.

The binding is immutable after first persistence. Replay of the same ExecutionStore write ID is
accepted only for byte-equivalent request facts; changed binding under the same ID conflicts. Every
later bundle revision preserves the complete binding. A binding may not be added to, removed from,
or changed on an existing Attempt. In particular, old PENDING or settled Attempts with no binding
remain unbound; no migration may infer a historical account from today's Catalog or a later
provider observation.

Catalog revisions are not transactionally pinned with the ExecutionStore CAS. The before/after
revision check detects drift during quota selection, and another live revision check is required
immediately before child handoff. Revocation remains authoritative even when the persisted binding
is unchanged. If a stronger atomic revision lease cannot be established at the actual launch
boundary, that race remains open and live dispatch stays disabled.

## Privacy and retention

Persist only SHA-256 account identifiers, never raw provider account IDs, emails, tokens, auth
records, or account response bodies. Treat account hashes as sensitive, stable identifying
metadata: restrict the execution database to its existing owner-only permissions, do not expose
hashes in `repr`, logs, exception strings, UI, prompts, Task reports, support bundles or ordinary
metrics. Do not use raw hashes as filenames, telemetry labels, or idempotency keys. Store only the
bounded allowlisted evidence source/reference and timestamps needed to audit provenance. A hash is
not anonymization and does not prove the identity source was truthful.

Keep the binding for the lifetime of the Run's retained Attempt history. Do not overwrite it when
Catalog settings, Profile credentials, enabled state, account hash, or quota availability changes.
Those changes trigger refusal/reselection; they do not rewrite historical evidence.

## Provider-boundary check is separate

The persisted binding is evidence of what the selector observed. It is not proof that the later
provider process uses the same authenticated account. The current Codex `account/read` check only
validates the account kind; stable account identity extraction and comparison have not been
verified. No live provider support is claimed.

A future Codex implementation must carry the exact binding through the parent-to-child request and
compare a fresh stable account hash from the same app-server/auth context immediately before
`thread/start` and again immediately before the actual `turn/start` send boundary. It must match
`observed_account_id_sha256` and the immutable Attempt binding. Missing expected identity, missing
current identity, mismatch, changed profile binding, or unsupported provider capability fails
closed before `turn/start`. The refusal is a known pre-dispatch outcome with no model turn; it is
not QUOTA or a provider retry. Parent-side validation alone is insufficient because the child owns
the app-server connection. Whether the pinned App Server version exposes the same stable account
identity at both points is an unresolved provider constraint. If it does not, do not enable live
automatic cross-Profile failover or claim safe identity enforcement.

`shared_quota_id` can conservatively merge quota buckets but cannot replace this provider check.
Unknown or mismatched account identity must not be interpreted as distinct accounts or as
permission to switch. Recheck Catalog settings and live Role/Profile restrictions at admission and
the launch boundary; a persisted binding never preserves revoked permission.

## Legacy data and storage version

Note 2026-11-12: for R1 the proposed [ExecutionStore v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md) supersedes the placement and version proposal in this
section: no `AttemptRecord` field is added and bundle JSON is unchanged; the format is bumped to
version 2 for the two companion tables by an explicit single-transaction upgrade that does not
require the maintenance fence. Legacy Attempts remain unbound and cannot take part in
cross-profile failover.

`AttemptRecord` inherits schema version 1 and `extra="forbid"`. A new optional field with default
null can decode historical JSON. Omitting null from serialization can preserve old fixture bundle
bytes, but new non-null bindings change Attempt, bundle, request and receipt JSON and old code will
reject that unknown field. This cannot be written silently as SQLiteExecutionStore format v1.

Proposed storage rule: bump the SQLite ExecutionStore format from version 1 to version 2 for the
first binding-bearing receipts. Keep the SQL table layout unchanged unless a reviewed migration
requires a schema change. New code may decode v1 rows as unbound legacy Attempts, but must not
authorize automatic cross-Profile switching from them. Old binaries must reject version 2 through
the existing unsupported-format check. Product Runtime code checks the ExecutionStore format
version during resource preflight; the current manifest and fixed-resource digest pin filesystem
identities, not the store version. They may remain unchanged across an in-place version upgrade.
The upgrade must independently fence incompatible executables. Existing-only startup must not
initialize, repair, or silently migrate a v1 database.

No ExecutionStore v1-to-v2 migration is implemented today. Before enabling format 2, a separate
reviewed offline migration must require a clean owner stop; verify exact application ID, format ID,
v1 metadata, v1 `user_version`, exact v1 DDL, complete receipt/head chains, and every old payload;
then atomically update only the metadata and `PRAGMA user_version` to 2. Preserve all v1 receipt and
request payload bytes exactly; old Attempts remain unbound. If verification or commit fails, leave
the database at v1 and refuse to open as v2. Test interruption before and after migration commit,
source-external installed wheels, and old-binary refusal of v2. The fixed resource manifest upgrade
must be explicitly coordinated with that migration. Until this path is implemented and accepted,
format-v2 writes and live dispatch remain disabled.

Do not bump TaskStore format solely for this nested Run-bundle field unless implementation proves
that TaskStore owns or serializes the Attempt payload; current source stores Run bundle receipts in
the separate ExecutionStore. Verify this assumption during implementation. Preserve fixture-only
Attempts with omitted null binding so fixed-fixture records and digests remain byte-identical.

## Focused acceptance tests

1. Schema tests cover strict hash syntax, tagged bucket shape, mutually exclusive fields, full
   Project/Task/Run/Step/Attempt/Profile/snapshot lineage, UTC timestamps, and equality with the
   pinned snapshot and Attempt.
2. Selection tests pin Catalog settings revision before and after observation; mutate revision,
   account hash, profile definition, enabled state, and credit restriction during the await and
   prove no bound Attempt or dispatch is created.
3. Bucket tests cover Catalog hash precedence, pinned `shared_quota_id` grouping, profile fallback,
   observed-only identity, missing hash, same observed hash across distinct Profiles, and a Catalog
   versus observed hash mismatch. Unknown hashes never prove distinct accounts.
4. Attempt write tests prove the binding is present in the first PENDING CAS and receipt/readback,
   before invocation registration and owner handoff. Inject a crash before CAS, after CAS, after
   acknowledgment loss, and before dispatch. Exact replay returns the same receipt; changed
   binding conflicts.
5. History tests prove existing Attempts with a binding cannot lose or mutate it, while legacy
   attempts remain absent and cannot be backfilled. The new Attempt cannot be appended without a
   binding in PRODUCT mode.
6. Codex boundary tests use only fake AppServer calls: missing/mismatched account identity before
   thread start or turn start prevents `turn/start`; the same expected binding survives the
   owner-child handoff. No live provider, credentials, or model turns are used.
7. Compatibility tests pin exact old fixture JSON/digests when binding is absent, decode v1
   ExecutionStore rows as unbound, reject automatic cross-Profile failover for legacy Attempts,
   and verify v1-to-v2 migration refusal/commit crash boundaries and old-binary v2 refusal.

## Unresolved constraints

- Whether the pinned Codex App Server exposes a stable comparable account identifier at both
  launch boundaries has not been verified. No implementation may substitute the quota observer's
  earlier hash for a fresh child-side check.
- The Catalog's `account_id_sha256` has no source/provenance field in `CatalogProfile`; the schema
  records the Catalog revision and value as a configuration claim, not as verified provider fact.
- `shared_quota_id` is a configured grouping declaration with no enforcement source. Treating
  equal IDs as one bucket is conservative; treating unequal IDs as separate provider accounts is
  not justified without observed provider hashes.
- ExecutionStore v1 has no migration API, while Product fixed-resource startup rejects a version
  mismatch. The proposed v2 migration requires its own accepted upgrade protocol and implementation
  before any write of the new field.
  Note 2026-11-12: the proposed [ExecutionStore v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md) specifies that upgrade path (explicit upgrade command,
  old/new binary refusal points); it is pending independent review and grants no authority.
- Full atomicity between Catalog read, Run CAS, TaskStore state, invocation registration and child
  provider launch does not exist. Rechecks narrow the race; they do not prove a cross-store lock.
