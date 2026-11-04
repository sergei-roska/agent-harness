# Product catalog and snapshot builder

Status: implemented M2-03d1 slice (decisions R1 and R2 of the accepted [M2 runner design](M2_RUNNER_DESIGN.md)). It is persistence and a pure builder only: no runner, no provider call, no Role is defined or approved by this slice. Test fixtures use test-only definitions.

## Purpose

The accepted configuration store holds only Project revisions and whole snapshots. The product catalog holds what a real Task needs to build them: account profiles, Role definitions with their status and approval facts, Agents, per-Project repository settings and runner limits. The accepted configuration store format and every contract model are unchanged; Role and Agent status never enter a `ConfigurationSnapshot`, so every existing snapshot digest is unchanged (pinned by a test).

## Files

- `src/agent_harness/state/product_catalog.py`: models, errors and the `ProductCatalog` Protocol.
- `src/agent_harness/state/sqlite_product_catalog.py`: `SQLiteProductCatalog(path, *, test_only_opt_in=False, timeout=1.0)`.
- `src/agent_harness/core/product_snapshot.py`: `build_product_snapshot`, `check_snapshot_provenance`, `require_product_snapshot`.

## Catalog store

Own SQLite file chosen by the caller, `application_id` 1096111184, format id `agent-harness-product-catalog`, version 1. Opening takes `BEGIN IMMEDIATE`; a recognized database is validated against the exact table and trigger DDL and the metadata, anything else non-empty or newer is refused with `UnsupportedStorageFormat`, damaged rows raise `StorageCorruptionError`, a busy or full database raises `StorageUnavailable`. No migration or repair exists. Multi-row reads run in one read transaction.

| Table | Holds | Mutability |
| --- | --- | --- |
| `profiles` | `CatalogProfile`: contract `AccountProfile`, `profiles_root_ref` (absolute path, no `..`), `enabled`, `allow_credit_use` (default off), optional `account_id_sha256` | head, CAS on `settings_revision`; the pinned `profile.revision` only moves forward and its provider cannot change |
| `roles` | `CatalogRole`: contract `RoleDefinition` plus status `TEST_ONLY` or `PRODUCT` | insert-only per (role id, revision), consecutive from 1; update and delete are blocked by triggers |
| `role_events` | approval facts: kind `APPROVED` or `REVOKED`, actor, time, sequence | append-only (triggers), alternating, non-decreasing time, CAS on the event count |
| `agents` | `CatalogAgent`: contract `AgentDefinition` plus status | head, CAS on the contract `revision`; one Agent per (Role revision, profile) |
| `repositories` | `ProjectRepositoryRecord` (M2-03c `ProjectRepositorySettings` fields) | head, CAS on `settings_revision` |
| `runner_limits` | `ProjectRunnerLimits`: 3 Attempts per Step, 4 Steps per Run, 8 model turns per Task by default (bounds 10, 10, 100) | head, CAS; unset returns the defaults with `settings_revision` 0 |
| `provenance` | `SnapshotProvenance` keyed by (project id, snapshot id) | insert-only (triggers); an exact retry is `UNCHANGED`, different data is a conflict |

Writes use `BEGIN IMMEDIATE`; an exact retry of identical content returns `UNCHANGED`, a stale or nonconsecutive expected revision raises `ProductCatalogConflict` and changes nothing.

## TEST_ONLY and approval rules

- `TEST_ONLY` Roles, Agents and provenance records are refused (`DefinitionTestOnlyRefused`) unless the catalog was constructed with `test_only_opt_in=True`. Reads never need the opt-in. `resolve_enabled_set` applies the same refusal to rows already stored, so a plain reopen of an opted-in database cannot enable them.
- A `PRODUCT` Agent must reference a `PRODUCT` Role revision. Only a `PRODUCT` revision can be approved.
- Approval is a catalog fact per Role revision: `approve_role` and `revoke_role_approval` append an event (actor, time) and need the current event count. The effective approval is the latest event when it is `APPROVED`.
- Only an approved `PRODUCT` Role revision can be enabled for a real Task (`RoleNotApproved` otherwise); a disabled profile cannot join a new snapshot (`ProfileNotEnabled`).

## Live restrictions

`get_live_restrictions(role_id, role_revision, profile_id)` returns `LiveRestrictions` from one consistent read: profile present and enabled, `allow_credit_use`, Role status and current approval, the catalog opt-in, `permits_attempt` and the reasons it is false. `permits_attempt` is true only for an enabled profile with an approved `PRODUCT` Role revision (or a `TEST_ONLY` revision in an opted-in catalog). The runner re-reads it before each Attempt; the pinned snapshot never changes, so a profile added later cannot join a running Run. What `allow_credit_use` gates is the runner's decision.

## Snapshot builder

`build_product_snapshot(catalog, configuration_store, project_id=, agent_ids=, global_instructions=, snapshot_id=, created_at=, project_name=, project_type=)`:

1. `resolve_enabled_set` reads the named Agents with their Roles and profiles and applies every refusal above. The enabled Role set is derived from the Agents; two revisions of one Role cannot be enabled together.
2. The Project definition is derived from the latest stored one. `workspace_ref` is the fixed `task-workspace` (R2: the current Task's workspace). A new Project revision is written only when the enabled Role or Agent set or `workspace_ref` changes; instruction overrides that no longer target an enabled definition are dropped in that revision. A new Project needs `project_name` and `project_type`; an existing one keeps its own (a different value is refused). A Project that enables plugins, MCP servers or skills is refused because the catalog has no extension pins.
3. The `ConfigurationSnapshot` is assembled from the accepted contracts, with Roles, Agents and profiles sorted by id, so the accepted validator holds.
4. Write order: provenance first, then the Project revision (CAS on the read head), then the snapshot. A crash therefore leaves at most an orphan provenance record, never a snapshot without one; re-running with the same arguments finishes the remaining writes. Reusing a snapshot id with different content raises `ProductCatalogConflict` (provenance) or `SnapshotConflict`. The two stores are separate files and the writes are not atomic.

`put_provenance` and `verify_provenance` check each claim against the catalog: a Role entry must match its immutable `roles` row (revision, status), each approval must equal a stored `APPROVED` event (sequence, actor, time), and an Agent entry must match the stored Agent while that revision is still the head (an older revision is not kept and cannot be re-verified, but a revision above the stored head is refused). A hand-written record claiming PRODUCT for a TEST_ONLY Role, or an invented approval, is refused (`ProvenanceClaimInvalid`).

The provenance lists every Role (status, approval fact) and Agent (revision, Role revision, profile, status) and the SHA-256 of the exact snapshot JSON. Later revocation does not rewrite it; the live restrictions carry the current approval.

## Runner guard

- `check_snapshot_provenance(catalog, snapshot)` re-verifies the recorded claims against the catalog and returns the provenance of exactly that snapshot or raises `ProvenanceMissing` or `ProvenanceMismatch` (also when a record written around the API makes claims the catalog does not hold).
- `require_product_snapshot(catalog, snapshot)` adds `SnapshotTestOnlyRefused` when the provenance lists a `TEST_ONLY` Role or Agent. The runner calls it for every non-fake adapter and fails closed on a missing record.

## Verification

```sh
uv run --locked pytest -q tests/unit/test_product_catalog.py tests/unit/test_product_snapshot.py
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src tests
uv run --locked pytest -q
```

The tests cover format and version refusal (foreign, newer, tampered schema and triggers, non-SQLite), CAS conflicts for every head record and stale writers across two connections, `TEST_ONLY` refusal without opt-in, unapproved and revoked Roles, snapshot validator satisfaction, provenance immutability (code and triggers), the missing-provenance crash window, and the unchanged fixture snapshot digest.

## Not covered

No Role definition or approval exists yet (AGENTS.md "Product Roles"); no runner reads this catalog yet; no secret storage (`credential_ref` stays a reference); profile `profiles_root_ref` is not checked against the filesystem; catalog files are not coordinated across machines or network filesystems.
