# Configuration and execution contracts

Status: M0-02 configuration and execution contracts passed independent acceptance; the execution slice also passed 50 targeted adversarial probes. These are versioned in-memory and JSON schemas; they are not a database format, execution API, product Role catalog, or authorization mechanism.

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

## Execution-record models (M0-02b)

| Model | Fields and meaning |
| --- | --- |
| `RunScope` | Explicit `project_id`, `task_id`, and `run_id`; nested execution records do not infer lineage from ambient context. |
| `ArtifactReference` | `artifact_id` plus the producing `RunScope`, retaining lineage when a Task refers to an earlier Run. |
| `TaskRecord` | Task/project/snapshot IDs, goal, immutable constraints and acceptance criteria, one of the eight Task states, timestamps, and result/validation ArtifactReferences. `COMPLETED` requires acceptance criteria and at least one validation reference. |
| `RunRecord` | RunScope, snapshot ID, Task state, timestamps, and optional Harness checkpoint reference. A checkpoint reference is not a provider session. |
| `StepRecord` | Step ID, RunScope, description, optional selected Agent, Task state, and timestamps. |
| `AttemptRecord` | Attempt ID, RunScope, Step/Agent/provider/Profile IDs, positive attempt number, outcome (`PENDING`, `RUNNING`, `SUCCEEDED`, `FAILED`, `CANCELLED`, `UNKNOWN`), and timestamps. |
| `ActionIntent` | Immutable action identity/scope, Step/Attempt/Agent/snapshot IDs, operation/target, canonical `arguments_json`, and optional idempotency key. Its computed `fingerprint` is not accepted from input. |
| `ActionRecord` | ActionIntent, outcome (`PLANNED`, `DISPATCHED`, `SUCCEEDED`, `FAILED`, `CANCELLED`, `UNKNOWN`), observation timestamps, and optional local result artifact IDs. |
| `ApprovalBinding` | Scope, action/Agent/snapshot IDs, and the exact intent fingerprint. |
| `ApprovalRecord` | Request actor/time, decision (`PENDING`, `APPROVED`, `DENIED`, `REVOKED`), decision actor/time, explicit grant expiry, and optional revocation facts. Revocation retains the original grant facts. |
| `ArtifactRecord` | Artifact ID, current RunScope, nonblank locator, claimed SHA-256, strict nonnegative byte count, optional media type, and creation time. |
| `ExecutionBundle` | One ConfigurationSnapshot, TaskRecord, current RunRecord, and immutable tuples of Steps, Attempts, Actions, Approvals, and Artifacts. It checks references contained in this one Run. |

Task business states are exactly `PENDING`, `RUNNING`, `WAITING_FOR_QUOTA`, `WAITING_FOR_APPROVAL`, `RECOVERING`, `COMPLETED`, `FAILED`, and `CANCELLED`. Terminal Task/Run/Step records require `created_at <= finished_at <= updated_at`; nonterminal ones cannot claim a finish time. An ExecutionBundle with a terminal Task also requires its current Run to be finished, with the Run finishing no later than the Task. Status values are data, not an authorized transition.

Pending Attempts have no start/finish time. Running Attempts require a start and no finish. Successful Attempts require start and finish; failed/cancelled Attempts require finish but may truthfully lack a start if they failed or were cancelled before starting. `UNKNOWN` may lack a confirmed finish time. Actions follow the corresponding dispatch rule: success requires dispatch and finish; failed/cancelled Actions require finish but may lack dispatch if they failed or were cancelled before execution began; unknown outcomes remain ambiguous and are not made retryable by the schema. Whenever present, a finish time cannot precede creation, and all timestamps must be ordered within their record.

Pending approvals have no decision metadata. Approved and denied approvals require decision actor/time; approved grants require an explicit expiry after the decision. Revoked approvals preserve the grant decision and expiry, plus revocation actor/time ordered after the grant. These records do not establish live authority.

### Action argument encoding and fingerprints

`ActionIntent.arguments_json` accepts a JSON-object string only. Schema v1 rejects duplicate keys at any nesting level, non-object roots, NaN/Infinity, floats overflowing to non-finite values, decimal tokens whose value would change when converted to a finite Python float, invalid surrogate strings, and nesting deeper than 256 objects/arrays. For example, `0.1` is accepted, while `1.0000000000000001`, `9007199254740993.0`, and underflowing `1e-999` are rejected. Exponents may normalize to an equivalent decimal token such as `1e2` to `100.0`. The encoding emits deterministic compact JSON with sorted object keys and ASCII escapes, preserving Unicode values when parsed. This project encoding is not RFC 8785 and does not claim cross-language numeric equivalence.

`ActionIntent.fingerprint` is SHA-256 over the schema-v1 deterministic encoding of the complete immutable action identity, scope, selected Agent, snapshot, operation, target, canonical arguments, and idempotency key. Input cannot supply or override this property. `ExecutionBundle` checks every ApprovalBinding against the exact referenced ActionIntent; changed arguments, target, scope, Agent, snapshot, or idempotency identity makes an old binding invalid. A digest does not authenticate an untrusted caller or replace action-boundary policy.

### One-run reference validation

- The Task, Run, and bundled snapshot must share project/task/snapshot identity. Current Steps, Attempts, Actions, Approvals, and Artifacts must use the current RunScope; IDs are unique within each collection. Step chronology fits in its Run, Attempt chronology in its Step, Action chronology in its Attempt, and Artifact creation in its Run.
- Step Agents must resolve in the snapshot. An Attempt must match its assigned Step and selected Agent, provider, and Profile; attempt numbers are unique per Step.
- An ActionIntent must resolve its Step and Attempt and match their Agent and the current snapshot. Its ApprovalBindings must resolve locally and match the computed fingerprint exactly.
- Action result artifact IDs and Task ArtifactReferences produced by this Run must resolve to current-run Artifacts. Current-run Artifacts cannot claim another scope.
- Task ArtifactReferences from another Run remain scope-qualified and must match the same Project and Task. The bundle does not verify that a prior-run artifact exists, its chronology, bytes, or content; that requires a future history repository. It does not reject a valid reference solely because the producing Run differs from the current Run.
- Empty PENDING bundles and UNKNOWN attempt/action outcomes are representable. Completed Task references record claimed validation evidence only.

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

Execution-record failures include cross-scope references, duplicate per-Step attempt numbers, missing current-run artifacts, invalid completion evidence, invalid terminal chronology, stale approval fingerprints, missing or ill-ordered grant expiry, ambiguous argument JSON, and attempted fingerprint injection. External JSON should use `model_validate` or `model_validate_json`, not Python object mutation. Historical expired grants remain valid data records; effective authorization requires a future live policy check.

## Limits of these contracts

- Secret references contain only a namespace and key. They are not a vault, credential, login check, or proof that a safe storage mechanism exists.
- Workspace references are lexical data. They do not check filesystem existence, symlinks, containment, access, or isolation.
- Capability and permission IDs are declarations, not grants or enforcement.
- Extension hashes are recorded identity claims. This slice does not load extension artifacts or verify their bytes.
- The global instruction bundle is Harness-owned input supplied by the caller; this package does not discover instructions from environment, CLI homes, repository files, or a global store.
- Frozen models and validators protect supported validation paths, not hostile Python code. Pydantic `model_construct` and `model_copy(update=...)` are trusted escape hatches and must not be treated as external-data validation or authorization checks.
- Task/Run/Step status values do not implement a transition engine. There is no persistence, history lookup, database referential integrity, provider contract, secret backend, execution preflight, live grant check, or runtime safety guarantee.
- Artifact locators and content digests are declarations; no file or URL is read and no artifact bytes are hashed. Completion evidence does not prove acceptance, safe filesystem access, or actual result truth. Unknown external outcomes are not permission to retry, and exactly-once effects are not claimed.
- M0-03 provider request/event/result contracts, M0-04 capability evidence, M0-05 recovery behavior, real product Roles, and UI remain open.
