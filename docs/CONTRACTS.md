# Configuration, execution and provider contracts

Status: M0-02 configuration/execution contracts and M0-03 provider exchange contracts passed independent acceptance; the execution slice also passed 50 targeted adversarial probes. M1-05a pure Runtime lifecycle contracts and M1-05e1 pure fixture submission request data are also independently accepted. M2-T1 adds implemented and independently accepted pure Product submission and Task-resume request envelopes; their separate SQLite stores are independently accepted offline and pinned as fixed Product Runtime resources. The Product Task submission and queue-only resume HTTP routes are implemented offline. Neither store grants dispatch authority by itself. The envelopes are not database formats, execution APIs, product Role catalog entries, or authorization mechanisms; see the [Product submission storage protocol](PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md) and [Task-resume storage protocol](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md).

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
| `ConfigurationSnapshot` | `snapshot_id`, aware `created_at`, embedded `global_instructions`, `project`, exact selected `roles`, `agents`, and `profiles`, `extension_pins`, and an optional `developer_tool_policy_sha256`. When absent, the optional field is omitted from JSON to preserve existing snapshot bytes and digests. |

### Snapshot relationship validation

- Role, Agent, Profile, and extension identifiers must be unique within their namespace. Project enabled-ID collections and instruction override targets cannot contain duplicates.
- Snapshot Role and Agent definitions must exactly match the Project's enabled Role and Agent IDs. A selected Agent must refer to an enabled pinned Role at the exact `role_revision`.
- Each Agent must refer to a pinned Profile with the same `provider_id`. The pinned Profiles must exactly equal the set of Profile IDs used by selected Agents. Multiple Agents may share one Profile.
- Role and Agent instruction overrides must point to enabled pinned definitions.
- Extension pins must exactly cover the Project's enabled Plugin, MCP Server, and Skill IDs, with no duplicate pins.
- An empty draft with no selected definitions, profiles, or extension pins is valid. These schemas do not decide whether a draft can execute; future preflight must make that decision.

An explicitly supplied global instruction bundle is embedded in each snapshot, so a later global-text change does not rewrite a previously created snapshot. Runtime must not look up ambient instructions when resuming from it. Fixed machine-enforced policy remains live authority and is not weakened or replaced by snapshot text.

`developer_tool_policy_sha256` is populated only when snapshot construction receives an explicit typed Developer tool policy. The builder checks the exact Project and snapshot IDs and requires the pinned, approved PRODUCT Developer v1 Role and PRODUCT Agent; the policy digest is included before provenance is computed. This is passive policy identity only: it does not activate a Role, create grants, or enable Developer execution. An absent policy preserves the legacy serialized snapshot and nested bundle bytes.

Every existing Developer control admission path now requires `snapshot.developer_tool_policy_sha256` to equal the selected `DeveloperToolPolicy.sha256`. Missing or different pins are refused before adapter construction or direct broker workspace/binding setup. This makes legacy unpinned Developer snapshots ineligible for mediated control; non-Developer admission is unchanged.

Developer control settings and the broker also require an explicit synchronous current-policy digest reader keyed by exact Project and snapshot IDs. Admission and each existing live-permission boundary require that reader to return the pinned policy digest; absent, changed or unreadable current state refuses. The broker rechecks after command input copying before dispatch and before returning any cached output, replacing the cached result with a denial when current policy or Role restrictions no longer permit it. Cancellation while draining a cached-result recheck propagates as cancellation and withholds output. This narrows stale-policy windows but is not an atomic revocation fence: authority may change after the last read. The private offline fixture requires an explicit reader; Product Runtime live composition does not wire one.

The settings-backed reader captures one immutable `ProductProviderRuntimeObservation`; every lookup revalidates that exact observation, reloads the pinned source, and requires the parsed exact-key policy digest to match the observation. It returns no digest for unknown Project/snapshot keys and never adopts replacement settings. Any changed, removed, invalid, symlinked, atomically replaced file, or incoherent observation refuses through the existing fail-closed check. This reader is injected only in the private offline composition fixture; Product Runtime and operator wiring remain absent.

Developer control also requires the exact snapshot's verified `SnapshotProvenance` entry to contain a PRODUCT Developer approval event. It uses `require_product_snapshot`, which refuses any TEST_ONLY Role or Agent in that provenance. At selection and broker admission, the current `StoredRole.approval` and profile `LiveRestrictions.role_approval` must both equal the pinned event. The broker repeats both comparisons at live action boundaries and before cached output. A later reapproval has a different event identity and does not authorize an older snapshot. As with the current-policy read, approval can change after its final check; this is not an atomic revocation fence. Non-Developer selection is unchanged.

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
- Task ArtifactReferences from another Run remain scope-qualified and must match the same Project and Task. The bundle does not verify that a prior-run artifact exists, its chronology, bytes, or content; those require separate history and content lookups. It does not reject a valid reference solely because the producing Run differs from the current Run.
- Empty PENDING bundles and UNKNOWN attempt/action outcomes are representable. Completed Task references record claimed validation evidence only.

These checks validate one bundle at a time and do not define Step/Attempt ordering across revisions. The SQLite ExecutionStore adds a bounded cross-revision preservation guard; its first receipt remains unconstrained, and it does not establish invocation settlement or retry authority. See [Execution Storage](EXECUTION_STORAGE.md).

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

## Product Task submission request (M2-T1)

`ProductTaskSubmissionRequest` is a pure validated request envelope for the additive Product Task
API. It contains a Project ID, caller request ID, expected Project revision, nonblank goal, at least
one nonblank acceptance criterion, optional constraints, and an optional
`display_title`. The title is user-authored presentation metadata, limited
to one printable line of up to 120 characters after trimming. It is fixed
with the submission and omitted from the normalized serialization when absent,
preserving the canonical bytes of earlier requests. The model rejects unknown
fields through the common contract model. Normalized canonical JSON sorts keys, uses compact ASCII JSON and is capped
at 131072 bytes. SHA-256 is an index digest only; idempotency equality must also compare the full
canonical JSON.

The model does not select a configuration snapshot, create a Task or Run, persist a request, grant
Role approval, authorize dispatch or define an HTTP route. Product request persistence and owner
reconciliation remain separate implementation work. It is independent of the fixture submission
catalog.

## Product Task resume request (M2-T1)

`ProductTaskResumeRequest` is a pure immutable request envelope containing a Project ID, exact Task
ID and caller request ID. All IDs use the common strict `OpaqueId` contract. Its canonical compact
ASCII JSON is capped at 512 bytes; SHA-256 is an index digest and exact identity comparison also
uses the complete canonical JSON. The request identity is scoped by Project and Task.

This envelope accepts no Task state, Run or Attempt ID, workspace path, provider command, Role,
profile, model, credential or retry policy. It does not verify that the scoped Task exists, persist
or deliver a resume request, acquire owner admission, recover or run a Task, or grant dispatch
authority. The separate [Task-resume storage protocol](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md)
defines the Product-only queue and owner boundary. Its standalone SQLite store is independently
accepted offline, and its existing-only database is pinned by Product fixed-resource digest v3.
The Product API body accepts only `client_request_id`; Project and Task scope come from the route.
The route verifies an exact existing PRODUCT Task before persisting the request and returns a
no-store receipt. Owner delivery remains a separate implementation gate.

## Limits of these contracts

- Secret references contain only a namespace and key. They are not a vault, credential, login check, or proof that a safe storage mechanism exists.
- Workspace references are lexical data. They do not check filesystem existence, symlinks, containment, access, or isolation.
- Capability and permission IDs are declarations, not grants or enforcement.
- Extension hashes are recorded identity claims. This slice does not load extension artifacts or verify their bytes.
- The global instruction bundle is Harness-owned input supplied by the caller; this package does not discover instructions from environment, CLI homes, repository files, or a global store.
- Frozen models and validators protect supported validation paths, not hostile Python code. Pydantic `model_construct` and `model_copy(update=...)` are trusted escape hatches and must not be treated as external-data validation or authorization checks.
- Task/Run/Step status values do not implement a transition engine. There is no full TaskStore/lifecycle engine, live-provider adapter or verified live-provider support, secret backend, execution preflight, live grant check, or runtime safety guarantee. Standalone [configuration persistence](STORAGE.md) implements its own project/snapshot schema and referential checks; it does not persist these execution records. The separate [SQLite execution backend](EXECUTION_STORAGE.md) persists validated per-Run bundle revisions and exact artifact metadata history, without global current-Task authority or graph integration.
- Artifact locators and content digests are declarations in these schemas; the models read no file or URL and hash no artifact bytes. The separate [artifact-content store](ARTIFACT_CONTENT.md) retains bytes under scoped identities and verifies size/SHA-256 through exact execution history. Its owned locator does not change the general ArtifactRecord schema. Byte identity and completion evidence do not prove Task acceptance, safe filesystem access, or actual result truth. Unknown external outcomes are not permission to retry, and exactly-once effects are not claimed.
- [Execution-store interfaces and artifact resolution](EXECUTION_STORAGE.md) validate write receipts and exact prior/current-Run metadata lookup through a supplied history port. The bounded SQLite backend separately tests atomic CAS/replay, concurrency and process-exit commit boundaries. The separately accepted offline graph bridge and artifact-content store do not add Task acceptance or automatic byte publication to that backend.
- M0-05 has an accepted [test-only recovery experiment](research/RECOVERY_PROTOTYPE.md); it does not add a production storage format or Runtime recovery to these schemas.
- The [offline fake adapter](FAKE_PROVIDER.md) consumes these data contracts behind explicit fixture opt-in. It does not establish real provider feasibility, process containment, authorization or Task acceptance.
- The [provider invocation journal](PROVIDER_INVOCATIONS.md) separately retains exact provider request/action plans, dispatch ordering and complete normalized adapter responses. A retained incomplete or UNKNOWN response does not become terminal success, live authority, retry permission or Task acceptance.
- The separate [offline Run graph bridge](OFFLINE_RUN_GRAPH.md) validates complete invocation receipts against real checkpoint and pending node-output identities and projects only the Run checkpoint reference. It preserves all business states/actions/timestamps and does not implement Task evaluation or full Runtime recovery.
- The separate [fixture evaluator](TASK_EVALUATION.md) pins immutable Task inputs and an explicit test-only digest/count plan, compares verified historical artifact bytes and computes an immutable report. It does not grant authority, infer acceptance from text, publish evidence or transition a Task.
- The separate [Task journal](TASK_STORAGE.md) adds immutable scoped revision/receipt contracts and bounded current-state transitions. It does not change TaskRecord's schema or make per-Run projections authoritative; Since M1-04j, post-Run COMPLETED, FAILED and CANCELLED records require [closure evidence](TASK_CLOSURE.md) that the journal verifies against the exact terminal Run revision, the retained invocation receipt and a decoded, byte-verified report; reading such records requires the invocation and content stores. The evaluation report models now live in `agent_harness.contracts.evaluation` and are re-exported unchanged from `agent_harness.core`.
- The separate [publication coordinator](ARTIFACT_PUBLICATION.md) saves bytes, appends the exact ArtifactRecord to the selected Run and declares the Task reference in a fixed recoverable order. Its encoded fixture evaluation report is a versioned durable byte format (report `schema_version`, `evaluator_id` and `evaluator_version`) pinned by a golden byte test. Publication does not transition, complete or accept a Task; a stored report is data, not authority.
- The separate [terminal Run projection](RUN_TERMINAL_PROJECTION.md) maps a settled retained receipt into terminal Attempt/Action/Step/Run values within the existing execution contracts. Run COMPLETED records finished execution, not Task acceptance; unresolved or unaccounted provider outcomes are not projected.
- The separate fixture-gated [closure coordinator](TASK_CLOSURE_COORDINATOR.md) derives `TaskClosureEvidence` from settled facts and recomputes the selected report before the journal's own verification. A COMPLETED fixture Task records a recomputed byte comparison, not product acceptance of real work.
- The separate fixture-gated [fixture Task graph](FIXTURE_TASK_RUNNER.md) composes the accepted steps as a re-entrant LangGraph graph; its spec and observation are test-only models, and its task-graph checkpoint file is a separate owned format.
- The additive [PRODUCT runner kind, projection, user review and closure](PRODUCT_CLOSURE.md) (M2-03d2, awaiting independent review) adds `TaskRecord.runner_kind` (`FIXTURE` default, omitted from serialization, so existing Task, bundle, journal and evaluation digests are unchanged and pinned), omitted-when-absent `end_reason` on Step and Run, `AttemptRecord.reconciliation`, the `USER_REVIEW` evaluation plan and report, the stored Task review fact, and the PRODUCT closure evidence form. Nothing executes a Task; fixture projection, closure and evaluation are unchanged.
- M0-04 provider feasibility evidence, production recovery integration, real product Roles, and UI remain open.

## Provider exchange models (M0-03)

All provider models are frozen `ContractModel` values with strict schema version 1, forbidden extra fields, tuple collections, JSON round trips, and inspectable Pydantic schemas. The module models data only. It does not start a provider, discover credentials, assemble instructions, authorize an action, schedule work, or dispatch a retry.

| Model | Fields and meaning |
| --- | --- |
| `ProviderIdentity` | Harness `provider_id`, adapter ID/version, and optional known provider version. These fields pin the declared implementation identity; they do not prove the executable matches it. |
| `CapabilityEvidence` | Source (`TEST`, `DOCUMENTATION`, `OBSERVATION`), reference, aware observation time, and strict `test_only` flag. Test evidence must be labeled test-only. |
| `CapabilityDeclaration` | Extensible `capability_id`, explicit `SUPPORTED`/`UNSUPPORTED`/`UNKNOWN`, and optional evidence. `SUPPORTED` requires evidence. |
| `CapabilitySet` | One `ProviderIdentity` plus unique declarations. `require_supported()` rejects absent, unknown, and unsupported required IDs. |
| `ProviderExecutionRequest` | Request and snapshot IDs; `RunScope`; Step, Attempt, Agent, Profile and provider identity; explicitly supplied instruction text, workspace reference, optional native model-selection text, timeout seconds bounded from 1 through 86400, and required capability IDs. Native session/model values remain text, not `OpaqueId`. |
| `ProviderEvent` | Request/scope/Attempt correlation, zero-based contiguous sequence, aware event time, and a discriminated progress or terminal payload. |
| `ProviderProgressPayload` | `PROGRESS` marker and message. Progress does not mean Task completion. |
| `ProviderTerminalPayload` | `TERMINAL` marker with `SUCCEEDED`, `FAILED`, `CANCELLED`, or `UNKNOWN`; it must agree with the result. |
| `ProviderError` | Distinct authentication, verified quota, transient failure, timeout, cancellation, unsupported capability, invalid request, provider failure, and unknown outcome cause kinds, with sanitized message/time and optional native code. It has no retry or dispatch flag. |
| `ProviderObservationEvidence` | Observation source (`READ_ONLY_SNAPSHOT`, `MODEL_PROBE`, `DECLARATION`, `TEST_FIXTURE`), reference/time, and strict authorization/test labels. A model-probe fact requires `authorized_model_probe=true`; a fixture requires `test_only=true`. This records provenance and does not initiate or authorize a probe. |
| `QuotaObservation` | Independent availability and billing classifications, timestamps, reset hint, and separate quota/billing evidence. Known availability or billing requires the corresponding evidence. Billing is `SUBSCRIPTION_INCLUDED`, `METERED`, or `UNKNOWN`; none authorizes spending. |
| `ProviderExecutionResult` | Correlated identity, outcome, optional confirmed start/finish, required observation time, optional process-termination fact, effect state (`NONE`, `COMPLETE`, `PARTIAL`, `UNKNOWN`), scoped artifacts, error, quota observation, an optional opaque `provider_session_ref`, and an optional `observed_cli_version`. |
| `ProviderEventBatch` | A request, immutable events, and optional result; validates contiguous sequence, nondecreasing event chronology, correlation, terminal uniqueness/order, and terminal/result agreement. |

Capability IDs remain open strings to allow evidence to evolve. Use explicit identifiers for materially distinct gates, for example `isolation.native_config`, `billing.metered_controls`, and `actions.external_write_control`; do not compress these into provider-specific booleans. A declaration is not enforcement. Test-only declarations are fixture evidence and must never be used as real provider support. The request's pure `validate_request_capabilities()` checks identity and requires every declared request requirement to be `SUPPORTED`; it does not infer requirements or approximate missing support.

`validate_request_lineage()` checks request snapshot/project, scope, Step/Attempt, Agent/Profile/provider, and workspace against an existing `ConfigurationSnapshot` and `AttemptRecord`. The snapshot does not contain adapter identity/version or a provider-version pin, so those remain explicit request identity claims; this helper does not prove their runtime value. Instructions and model selection are caller-supplied data and are not synthesized or resolved from ambient state. The helper does not validate Attempt lifecycle state or permissions.

Event batches allow an empty event list or progress-only prefix with or without a result. Every event in a batch with a result must be observed no later than the result's `observed_at`. If a terminal event is present, it requires a result and they must share request/scope/Attempt identity and outcome; no event may follow a terminal event. A terminal event may be recorded after `finished_at`, since it is a separate observation, but not after result observation. Sequences start at zero and have no gaps; event timestamps cannot move backward. A process exit, terminal diagnostic, or provider `SUCCEEDED` is not Task acceptance or `COMPLETED` state.

For results, `observed_at` is when the Harness records the result. Known terminal outcomes require `finished_at`; `UNKNOWN` may omit it and must keep effects `UNKNOWN`. Start/finish are confirmed facts, so failures or cancellations before dispatch do not need a fabricated start. Start, finish, and error times cannot follow result observation. Timeout and observed cancellation are causes, not necessarily final outcomes: either cause may accompany `UNKNOWN` when process termination and effects remain unresolved, without a fabricated finish. A timeout cause may accompany only `FAILED` or `UNKNOWN`; a cancellation cause may accompany only `CANCELLED` or `UNKNOWN`. `UNKNOWN_OUTCOME` also requires unknown outcome/effects; it cannot accompany a known outcome. Other definitive failure causes require `FAILED`, and a verified quota cause requires exhausted quota evidence. Successful results require a confirmed start, no error, and effects known to be `NONE` or `COMPLETE`; no external side effect is required for success. Artifact references must use the result's producing `RunScope`. `PARTIAL` and `UNKNOWN` effects remain representable after timeout, cancellation, or failure; they do not authorize replay. Process termination is nullable, including for unknown outcomes, because process state and effect state are separate facts.

`provider_session_ref` (additive, default `None`, `ProviderText`) carries the provider-native session or thread identifier once the provider confirmed it, for example the Codex thread id after `thread/start` succeeded; it is opaque text, not an `OpaqueId`, and it is what a later resume slice would reference. Its presence proves only that the provider created the session; it implies no outcome, effect state, resume permission or live ownership. Its absence does not prove no session was created: if `thread/start` reached the provider but its acknowledgement was lost, the Harness may not know the session ID. The field is omitted from every serialization (`model_dump`, JSON) while it is `None`, so canonical dumps and the provider invocation receipt digests of results produced before the field existed stay byte-identical; a test pins a digest produced by the pre-change code. A set value is serialized and therefore changes the digest of that response. Results that omit the field in stored JSON still validate.

`observed_cli_version` (additive, default `None`, `ProviderText`) is the CLI version token parsed from a provider `initialize.userAgent` once that handshake completed (`unknown` when the token is absent or unparseable). It is audit text only: it does not pin a release, refuse a run, or authorize spending. The field is omitted from every serialization while it is `None`, so earlier receipt digests stay byte-identical. A set value is part of the existing invocation receipt JSON. The invocation store format is unchanged.

`ProviderInvocationPlan.live_actions` (additive, `"NONE"` default or `"PROVIDER_REQUESTED"`) says the provider may request approvals in-turn, whose intents are then journaled in the version-2 invocation store (see the [live action journal](PROVIDER_INVOCATIONS.md#live-action-journal-store-format-2-m2-03a)). It is omitted from every serialization while `NONE`, so plan JSON and the receipt digests and fingerprints of earlier plans stay byte-identical; a test pins plan JSON, its SHA-256 and a receipt fingerprint produced before the field existed. The plan model lives in `agent_harness.state.invocations`, not in `contracts/`; no `contracts/` model changed.

Quota and billing are separate claims with separate provenance. `reset_at` is only a provider-reported hint and never makes an observation fresh. A known quota state is not evidence of billing mode, and neither claim implies scheduler availability or permission to spend. `MODEL_PROBE` provenance is valid data only when its record says it was explicitly authorized; this schema neither grants that authorization nor performs a model turn. The result contract stores no credentials, native homes, ambient environment dumps, executable command lines, or raw process diagnostics. Diagnostic text/native codes must be sanitized by the caller.

These models are provider-neutral exchange schemas, not an adapter, provider feasibility result, isolation guarantee, authentication implementation, quota refresh, Spending Guard, process supervisor, durable event log, Task transition engine, or recovery protocol. They do not validate artifact existence/content or prove that declared support works. M0-04 must establish provider/version-specific evidence before any live capability is treated as supported.


## Runtime lifecycle models (M1-05a)

The additive `agent_harness.contracts.runtime` module, re-exported from `agent_harness.contracts`, defines pure Runtime lifecycle data. See [Runtime Lifecycle Contracts](RUNTIME_CONTRACTS.md) for the complete implemented API and the [accepted implementation sequence](RUNTIME_CONTROL_DESIGN.md) for later gates.

| Model | Data and constraints |
| --- | --- |
| `LocalProcessIdentity` | Canonical lowercase boot UUID, strict positive signed-32-bit PID and nonnegative signed-64-bit process start ticks; explicitly supplied observations only. |
| `RuntimeOwnerIdentity` | Runtime OpaqueId, positive generation through 2**63 - 1, and a 64-character lowercase hexadecimal coordination token. |
| `RuntimeOwnerRecord` | Owner/process identity, one of six Runtime states, ordered aware timestamps, terminal finish requirements and bounded failure/recovery reasons. |
| `RuntimeCommand` | Immutable START or STOP identity, actor, target generation, request/deadline times with a positive interval no longer than 86400 seconds. START can target initialized zero but must leave room for its next generation; STOP targets a positive generation. |
| `RuntimeCommandRecord` | Pending or acknowledged outcome, exact Runtime/operation/generation/state binding, reasons and chronology. PENDING has no decision fields; SUCCEEDED requires RUNNING for START or STOPPED for STOP; unresolved or failed outcomes cannot claim that successful state. |

All five models retain strict schema version 1, immutability, forbidden extras and supported JSON/schema validation. Existing public models and schemas are unchanged. Historical deadlines and late acknowledgment observations remain valid data; no constructor reads the clock or authorizes an expired operation. A token or process/state record is not proof of live ownership, termination, authorization or execution. This adds no persistence, transition authority, process/lock coordinator, HTTP route, provider, Task integration or new supported launch command. Runtime and Task states remain distinct.

M1-05a acceptance: five focused tests and 754 full-suite tests, locked sync, Ruff lint/format, mypy, wheel/sdist and source-external installed-wheel validation passed. All 36 preexisting public model schemas remained identical, and all 47 applicable exact locked runtime dependency versions matched. Source commit `8e98b74` passed independent shared-contract review.

## Fixture submission request envelope (M1-05e1)

The independently accepted [FixtureSubmissionRequest](SUBMISSION_CONTRACTS.md) adds a pure frozen schema-v1 envelope with strict fixture opt-in, caller-supplied Runtime/submission/actor IDs, UTC requested_at, RunScope and an opaque canonical spec_json plus its SHA-256. Both raw UTF-8 and normalized ASCII payloads are capped at 1,048,576 bytes; the existing JSON encoding rejects duplicates, nonfinite/precision-loss values, surrogates and excessive nesting. A read-only request_sha256 property hashes the complete normalized envelope and is not a schema field.

Even a matching empty object is valid opaque payload here. The model does not validate a FixtureTaskSpec, actual configuration, authorization or state. Future submission/dispatch must independently decode/revalidate the spec, scope/digest and live requirements before IO/actions. No catalog, Task, Runtime owner or provider behavior is added. Prior public schemas remain unchanged.


## Fixture submission catalog boundary (M1-05e2)

The independently accepted [standalone catalog](FIXTURE_SUBMISSION_CATALOG.md) adds frozen schema-v1 receipt, stored request, summary, cursor and page models plus a synchronous port under state. Receipts bind a normalized opaque request digest to its Runtime/submission/RunScope and original sequence/time. Pages expose at most 64 summaries within a fixed Runtime watermark, without spec_json. The backend owns the separate catalog format, global small-index integrity, immutable retention and exact replay; these facts do not certify a FixtureTaskSpec, configuration, Task or execution permission. Existing public schemas and exports retain their behavior.

## Pure fixture dispatch intent (M1-05e4b1)

The [direct-module intent model](DISPATCH_INTENT_CONTRACTS.md) is independently accepted. It binds caller intent, existing catalog receipt, owner/control/START and prepared configuration-history claims with strict Runtime/mapping checks and a complete normalized canonical digest. It performs no IO or clock read, and supplies no persistence, claim or execution authority. The existing public schemas/exports remain unchanged; no catalog, control, Task or source fact is verified merely by constructing this model.


## Immutable fixture dispatch-intent retention (M1-05e4b2a)

The [standalone backend](DISPATCH_INTENT_STORAGE.md) implements the accepted
[retention protocol](DISPATCH_INTENT_STORAGE_PROTOCOL.md) and passed independent
acceptance. Direct-module frozen receipt, stored intent, summary, cursor and
page models plus a synchronous port extend state/dispatch.py without changing
the original intent schema or package-level exports. Receipts bind the original
canonical intent, Runtime/submission/RunScope and first sequence/time. Retention
checks internal claims only; it does not certify catalog, source, control, lease
or Task facts and provides no observations, consumption or dispatch authority.


## Caller-reported fixture observations (M1-05e4b2b)

The [standalone journal](DISPATCH_OBSERVATIONS.md) passed independent acceptance
against the [accepted protocol](DISPATCH_OBSERVATION_PROTOCOL.md).
Direct-module pure runner-return claim, observation, receipt, stored report,
summary, cursor and page models retain exact original intent context and
separately identify the observer. The return claim mirrors actual fixture runner
JSON within explicit revision bounds; it does not import or execute core.
Reported CLOSED is not verified Task closure. Missing reports remain ambiguous;
no report supplies a lease, consumption, settlement or permission to retry.
Existing package exports, all prior models and owned intent formats are intact.


## Historical control facts (M1-05e4b3a)

The accepted [protocol](RUNTIME_CONTROL_HISTORY_PROTOCOL.md) defines two new
direct-module frozen models and an optional history read port. The additive
[implementation](RUNTIME_CONTROL_HISTORY.md) passed independent acceptance.
An observation binds the exact global receipt cutoff to independently selected
owner-generation and command revisions from one read transaction. Selected
records retain global storage revisions, not entity ordinals. It does not
reconstruct a historical head or establish active ownership, live authority,
Task outcome or retry permission. Existing public schemas/exports remain intact.


## Actual fixture intent binding (M1-05e4b3b)

The [independently accepted context](FIXTURE_INTENT_BINDING.md) checks exact
retained originals, historical owner/START facts and actual preparation/spec/
configuration before retaining an intent. Its handle retains the existing child
lease through caller use and refuses access after exit. Normalized models cross
the boundary; no new durable format or authority marker is added. It creates
no Task, Run, report, process or dispatch permission. The separately accepted
[observation audit protocol](FIXTURE_OBSERVATION_AUDIT_PROTOCOL.md) now has an
[independently accepted implementation](FIXTURE_OBSERVATION_AUDIT.md).

## Fixture observation support (M1-05e4b3c)

The direct-module frozen `FixtureObservationAudit` classifies a retained caller
report as `JOURNAL_CLOSURE`, `SCOPED_REVISIONS` or `CALLER_REPORT_ONLY`. Strict
support/status/revision/state relationships constrain its shape; constructing
the model alone certifies no facts. The audit function requires an open bound
intent, fixture opt-in and explicit fixture-mode control store. Non-BUSY reports
also require exact Task/Run/invocation reads; CLOSED additionally matches the
Task journal's independently verified closure. The existing package exports,
schemas and storage formats are unchanged. Transient caller statuses grant no
retry or execution authority; the implementation is independently accepted.
