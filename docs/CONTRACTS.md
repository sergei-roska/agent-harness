# Configuration contracts

Status: M0-02a implementation. These are versioned in-memory and JSON schemas; they are not a database format, execution API, product Role catalog, or authorization mechanism.

## Common model rules

All exported models inherit `ContractModel` and expose `schema_version`, currently the integer `1`. A missing version defaults to 1. Unknown fields and unsupported versions are rejected. The version validator requires an actual integer, so `true`, `1.0`, and `"1"` do not stand in for version 1.

| Type | Contract |
| --- | --- |
| `OpaqueId` | Strict ASCII identifier, 1-64 characters, matching `^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$`. IDs are Harness-owned names, not provider session IDs. |
| `Name` | Strict, nonblank text up to 128 characters. |
| `InstructionText` | Strict string with no normalization or ASCII restriction. User-provided Unicode is preserved. |
| `PositiveRevision` | Strict integer greater than zero. |
| `PositiveLimit` | Strict integer from 1 through 64. |
| `Priority` | Strict integer; ordering semantics are not defined by this schema. |
| `ReservePercent` | Strict integer from 0 through 100. The default target is 25 percent. |
| `AwareUtcTimestamp` | A timezone-aware datetime or ISO 8601 string with a timezone; normalized to UTC. Naive and numeric timestamps are rejected. |

Models are frozen and collection fields are tuples. Pydantic detaches ordinary caller-owned lists when validating tuple fields. JSON arrays are accepted and serialized as arrays. The supported external-data boundary is Pydantic's `model_validate` and `model_validate_json`; `model_dump_json` followed by `model_validate_json` round-trips the supported representation. `model_json_schema()` exposes fields and the schema version for machine-readable inspection.

Example validation using non-production fixture data:

```python
from agent_harness.contracts import ConfigurationSnapshot

snapshot = ConfigurationSnapshot.model_validate_json(serialized_configuration)
serialized_again = snapshot.model_dump_json()
schema = ConfigurationSnapshot.model_json_schema()
```

## Configuration models

| Model | Fields and meaning |
| --- | --- |
| `SecretReference` | `namespace`, `key`: opaque reference components only; no secret value or backend behavior. |
| `AccountProfile` | `profile_id`, `revision`, `name`, `provider_id`, optional `credential_ref`, optional `shared_quota_id`. The credential reference may be absent in a draft. |
| `RoleDefinition` | `role_id`, `revision`, `name`, `base_instructions`, declared `capability_ids`, declared `permission_ids`. This schema does not create or approve a product Role. |
| `AgentDefinition` | `agent_id`, `revision`, `name`, `role_id`, `role_revision`, `provider_id`, `profile_id`, optional `instructions`, strict `priority`, `max_concurrency` (default 1), declared capabilities and permissions. |
| `ExecutionPolicy` | `allocation_strategy` (`adaptive`, `sequential`, or `role_based`), `target_reserve_percent` (default 25), `max_concurrency` (default 1). |
| `RoleInstructionOverride` | `role_id`, project-specific `instructions`. |
| `AgentInstructionOverride` | `agent_id`, project-specific `instructions`. |
| `ProjectDefinition` | `project_id`, `config_revision`, `name`, lexical `workspace_ref`, extensible nonblank `project_type`, project `instructions`, enabled Role/Agent/Plugin/MCP/Skill IDs, Role and Agent instruction overrides, and `execution_policy`. |
| `GlobalInstructionBundle` | Harness-owned `bundle_id`, `revision`, and instruction `text`, explicitly supplied to snapshot construction. |
| `ExtensionPin` | `kind` (`plugin`, `mcp_server`, `skill`), `extension_id`, nonblank `version`, and claimed lowercase SHA-256 `content_sha256`. |
| `ConfigurationSnapshot` | `snapshot_id`, aware `created_at`, embedded `global_instructions`, `project`, exact selected `roles`, `agents`, and `profiles`, and `extension_pins`. |

### Snapshot relationship validation

- Role, Agent, Profile, and extension identifiers must be unique within their namespace. Project enabled-ID collections and instruction override targets cannot contain duplicates.
- Snapshot Role and Agent definitions must exactly match the Project's enabled Role and Agent IDs. A selected Agent must refer to an enabled pinned Role at the exact `role_revision`.
- Each Agent must refer to a pinned Profile with the same `provider_id`. The pinned Profiles must exactly equal the set of Profile IDs used by selected Agents. Multiple Agents may share one Profile.
- Role and Agent instruction overrides must point to enabled pinned definitions.
- Extension pins must exactly cover the Project's enabled Plugin, MCP Server, and Skill IDs, with no duplicate pins.
- An empty draft with no selected definitions, profiles, or extension pins is valid. These schemas do not decide whether a draft can execute; future preflight must make that decision.

An explicitly supplied global instruction bundle is embedded in each snapshot, so a later global-text change does not rewrite a previously created snapshot. Runtime must not look up ambient instructions when resuming from it. Fixed machine-enforced policy remains live authority and is not weakened or replaced by snapshot text.

## Invalid input examples

The following are rejected by the supported validation methods:

```python
ConfigurationSnapshot.model_validate({"schema_version": True})
ConfigurationSnapshot.model_validate({"schema_version": 2})
ConfigurationSnapshot.model_validate({"unknown_field": "value"})
ExecutionPolicy.model_validate({"max_concurrency": 1.0})
ExecutionPolicy.model_validate({"target_reserve_percent": 25.0})
ConfigurationSnapshot.model_validate({"created_at": 1798156800})
```

Other invalid configurations include duplicate IDs, a stale or missing Role revision, an Agent/Profile provider mismatch, extra pinned Profiles or definitions, a dangling or repeated override target, or missing/extra extension pins. The focused unit tests exercise these cases using non-production fixture definitions.

## Limits of these contracts

- Secret references contain only a namespace and key. They are not a vault, credential, login check, or proof that a safe storage mechanism exists.
- Workspace references are lexical data. They do not check filesystem existence, symlinks, containment, access, or isolation.
- Capability and permission IDs are declarations, not grants or enforcement.
- Extension hashes are recorded identity claims. This slice does not load extension artifacts or verify their bytes.
- The global instruction bundle is Harness-owned input supplied by the caller; this package does not discover instructions from environment, CLI homes, repository files, or a global store.
- Frozen models and validators protect supported validation paths, not hostile Python code. Pydantic `model_construct` and `model_copy(update=...)` are trusted escape hatches and must not be treated as external-data validation or authorization checks.
- No persistence migration, version upgrade path, task/run/step records, provider contract, secret backend, execution preflight, or runtime safety guarantee is implemented here.
