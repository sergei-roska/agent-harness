# M1-05d2 local operator protocol

Status: independently accepted concrete protocol on 2026-10-25. The accepted
[local service](LOCAL_CONTROL_SERVICE.md) remains the M1-05d2 facade for the original
operations. The [operator implementation](LOCAL_OPERATOR.md) is subsequently independently
accepted and documents additive Product owner and repository operations. This protocol does not
authorize Task execution.

## Scope and entry

Add the installed module `agent_harness.control_plane.operator`, invoked as:

```sh
python -I -m agent_harness.control_plane.operator --state-root /absolute/owned/root --runtime-id runtime.main OPERATION --input request.json
```

The supported interpreter and installed package are required, as for the accepted
empty-owner process. Checkout development uses `uv run --locked python -I -m`
with that same module. No console script, shell launcher change, HTTP route, UI,
automatic startup or environment/native-home discovery is added. Invocation is
explicit local same-UID authority over one already provisioned root. Import and
`--help` do not construct a service or touch either store. No default root or ID
exists; no root is created, canonicalized, repaired or adopted by the operator.
The existing service validates the explicit absolute canonical Path and Runtime
OpaqueId. Native argv/paths are never interpreted as shell commands.

The eight operations specified below go through LocalControlService. Do not access SQLite, owner locks
or the controller's private fields directly. Preserve domain independence,
accepted storage formats and service/controller budgets. No listing, automatic
revision allocation, rollback, restart, kill, Role activation, Task operation,
provider, quota or credential operation is added.

## Requests and parsing

OPERATION is one of the eight exact names below. Every operation except
runtime-inspect requires exactly one `--input PATH`; `--input -` reads binary
stdin. runtime-inspect forbids --input and does not read stdin. A named request
path is an explicit import source, unrelated to state-root authority. It must
be a regular file opened without following a final symlink, using close-on-exec
and nonblocking flags so a FIFO cannot block before rejection. Validate the open
descriptor with fstat, then perform a bounded read. Never write the request file.
Parent-path/same-UID replacement and filesystem stalls remain local trust limits.

Read at most 1,048,577 bytes and accept at most 1,048,576 bytes, decoding strict
UTF-8 without a BOM. One complete JSON object is required. Reject duplicate keys
at every level, NaN/Infinity, trailing documents, malformed encoding, excessive
nesting (maximum 64 containers) and non-object roots. Stdin is an explicit
stream: bounded bytes do not provide a time deadline for an unclosed producer.
No background reader, timeout thread or claim of a hard I/O deadline is added.

Use separate frozen ContractModel request wrappers, schema_version 1 with the
existing default/version rule and forbidden extras. JSON scalars retain their
types; do not coerce bool/string/float into revisions or generations. All parsing,
scalar/model validation, operation/Runtime binding and required/forbidden input
checks complete before constructing LocalControlService or opening state.
Existing strict model validation remains authoritative; add no permissive JSON
path or trusted model_construct/model_copy boundary.

| Operation | Request fields besides schema_version | Service method |
| --- | --- | --- |
| project-save | project: ProjectDefinition; required expected_previous_revision: strict positive int or null | save_project_revision |
| project-read | project_id: OpaqueId; revision: strict positive int | get_project_revision |
| project-latest | project_id: OpaqueId | get_latest_project |
| snapshot-save | snapshot: ConfigurationSnapshot | save_snapshot |
| snapshot-read | project_id: OpaqueId; snapshot_id: OpaqueId | get_snapshot |
| runtime-start | command: RuntimeCommand with START and matching CLI runtime_id | runtime_start |
| runtime-stop | command: RuntimeCommand with STOP and matching CLI runtime_id | runtime_stop |
| runtime-inspect | No input document | runtime_inspect |

No command IDs, actors, request times, deadlines, generations, project revisions
or snapshot contents are generated or changed. To start or stop, the operator
must supply the complete immutable command. Inspect first to choose a target;
inspection is not a reservation and concurrent changes may reject that command.
Past deadlines remain valid historical input and receive existing controller
handling, without extension or retargeting. An input-size cap is an operator
transport bound, not a new restriction on the existing Python service.

## Additive Product repository settings operations

The implementation additionally exposes `product-repository-save` and
`product-repository-read`. These are explicit local authoring operations for an
already provisioned Product root; they use a separate facade over the existing
Product catalog and do not construct Product Runtime resources. Save accepts
`repository: ProjectRepositoryRecord` and required
`expected_settings_revision: strict positive integer or null`; read accepts
`project_id: OpaqueId`. The catalog's existing compare-and-swap rules govern
revision 1 creation, consecutive revisions, exact retries and stale-write
refusal. Save result and read response use the existing configuration result
envelopes; missing read returns NOT_FOUND.

Before catalog access, the operator verifies every current fixed Product store,
the shared directories and owner lock, and the exact Runtime identity in the
PRODUCT_DISPATCH control store. The catalog is opened existing-only, with no
automatic initialization or migration. This command does not verify that the
explicit repository path is an existing or safe checkout. It does not author a
Project, snapshot or manifest, approve or activate Roles, add Agents or profiles,
store credentials, or start a provider. A roleless Project can be saved
separately through `project-save`; these records alone do not make the root
start-ready. See [the operator implementation guide](LOCAL_OPERATOR.md#staging-a-project-and-repository)
for staged request examples and readback commands.

The implementation also exposes `product-profile-stage` and
`product-profile-read` through that existing-root facade. Stage accepts
`profile: CatalogProfile` and required `expected_settings_revision`; read accepts
`profile_id: OpaqueId`. Stage and read require `enabled=false`,
`allow_credit_use=false`, `profile.credential_ref=null`, and
`account_id_sha256=null`; all other CatalogProfile validation and CAS rules still
apply. Read refuses a stored record that has any of those fields enabled or
populated. The path in `profiles_root_ref` is only validated as an absolute
reference by the contract; these operations do not create or inspect it, read
auth files, configure the separate credential store, observe quota or call a
provider. They do not add/activate a Role or Agent or create a snapshot/manifest.
See [the operator implementation guide](LOCAL_OPERATOR.md#staging-an-inactive-profile)
for the complete request shape.

The implementation also exposes `product-preparation-status` with a required
Project ID and optional bounded explicit Profile IDs.
It reports existing Project/repository/catalog facts and safely loaded manifest
binding state. It omits instructions, Profile paths, credential-reference
values and account-hash values; it reports only whether the latter two are set.
It never reads Profile homes or authentication state. The result always reports startup readiness as `NOT_ASSESSED`; this is a
status report, not a replacement for Product startup validation. A missing or
invalid manifest, Role/Agent/Profile, or repository setting is reported as
incomplete. Snapshot discovery remains unchecked. Provider configuration,
credential usability, quota and checkout state remain unverified.

The implementation also exposes `product-manifest-save` and
`product-manifest-read`. Save accepts the strict `ProductRuntimeManifest` model
and requires the manifest Runtime ID to match the CLI Runtime ID. It validates
each binding against an existing Project with that Role ID already enabled and
the latest catalog Role revision already approved as PRODUCT. Save does not
write Project, catalog, Role, Agent, Profile, approval, snapshot or provider
records. It creates the manifest only when absent, with same-directory atomic
no-replace publication; exact canonical bytes retry as unchanged and different
existing content is refused. Read takes no input and uses the existing safe
manifest loader. This command is not a readiness or startup validator; Product
START continues to perform complete resource and execution-basis checks.

The implementation also exposes `product-snapshot-build` and
`product-snapshot-read` for an existing Project on an existing Product root.
Build accepts `project_id`, a non-empty unique `agent_ids` array,
`global_instructions: GlobalInstructionBundle`, `snapshot_id`, and an aware
`created_at`. It wraps `build_product_snapshot`, which requires selected
PRODUCT Agents, approved PRODUCT Role revisions, and already-enabled Profiles.
It may save a new Project revision to pin the selected Role/Agent set and the
fixed `task-workspace` binding; it does not create or approve catalog records
or change Profile settings. The response includes the snapshot, immutable
provenance, and the existing builder's per-write results.

Optional `expected_developer_tool_policy_sha256` is a strict lowercase SHA-256
and explicit opt-in. With this field, the operator safely loads the existing
provider-runtime settings, resolves exactly one typed Developer policy for the
request Project and snapshot using the existing policy codec, and checks its
computed digest against the expected value. Without the field, settings policy
matches are ignored and the snapshot stays unpinned. The builder still checks
the policy's Project/snapshot identity and approved Developer Role/Agent. The
response contains only the digest, not policy or provider-settings content;
this pin creates no grant, activation, or execution authority.

The safely loaded settings observation is revalidated before the builder writes,
but that check and the snapshot writes are not atomic. A settings change in the
gap can leave the snapshot pinned to the explicitly requested historical
digest. The runtime Developer grant gate refuses absent or changed current
Project/snapshot policy digests; Product live composition does not yet wire that
gate. This operator therefore does not claim an atomic source-to-snapshot
binding or establish live eligibility.

Build preserves the existing write sequence: provenance, Project revision,
snapshot. An interruption can leave an orphan provenance record. An exact
retry completes the remaining writes only while the relevant catalog and
Project facts remain unchanged. A Project CAS race after provenance was written
can leave an orphan provenance record; retrying the same snapshot ID can then
conflict, so inspect state and use a new ID for changed facts. Changed heads or
conflicting immutable keys are refused. The builder checks for a conflicting
pre-existing snapshot before creating provenance. Read accepts `project_id` and
`snapshot_id`; it returns both records only after `check_snapshot_provenance`
verifies the exact snapshot digest and current catalog claims. Missing or
mismatched provenance is refused.
Neither operation accesses authentication or provider state, approves Roles,
enables Profiles, starts Runtime, or asserts startup readiness.

## Output and exit status

Except for successful --help (ordinary ASCII usage text and exit 0), stdout is
one compact ASCII-escaped JSON object followed by LF. Serialize the complete
response before writing any stdout bytes; no progress messages, logging, raw
exceptions, tracebacks or stderr diagnostics accompany handled failures. Disable
argparse abbreviation and replace its default usage/error exit with this JSON
failure path. Standard KeyboardInterrupt or a broken output stream may prevent
a response; neither authorizes cleanup, signaling or another command.

The envelope always has schema_version 1, operation (the validated operation
name, otherwise null), status, data, and error. Error is null except for ERROR;
then data is null and error contains only an allowlisted code and fixed English
message. No exception message/cause, input excerpt, argv, file path or environment
is echoed. Data is null for NOT_FOUND. Serialize at most 8,388,608 bytes before
the LF. Oversized results become a small OUTPUT_LIMIT ERROR without partial data.
A read may retrieve a service record larger than this transport supports.

| Status | Exit | Meaning |
| --- | --- | --- |
| OK | 0 | Configuration result present/saved, Runtime inspection returned, or retained command outcome SUCCEEDED |
| ERROR | 2 | INVALID_REQUEST for argv, input JSON/schema/scalar or command operation/identity errors |
| NOT_FOUND | 3 | An exact service read returned None |
| ERROR | 4 | CONFIGURATION_CONFLICT or PROJECT_REVISION_MISSING from accepted configuration errors |
| ERROR | 5 | INPUT_IO, UNSAFE_STATE, STORAGE_UNAVAILABLE, STORAGE_CORRUPTION, UNSUPPORTED_STORAGE, CONTROL_STORAGE, SPAWN_FAILED, OUTPUT_LIMIT or INTERNAL_ERROR |
| UNRESOLVED | 6 | Command outcome PENDING or UNKNOWN, regardless of the wait flag |
| COMMAND_FAILED | 7 | Command outcome REJECTED or FAILED |

Configuration save data is exactly {"result":"created"} or
{"result":"unchanged"}. Read data is the accepted ProjectDefinition or
ConfigurationSnapshot JSON representation. Returned configuration is explicitly
requested user data, including instructions and secret references; the operator
does not dump stores or read native secrets. Operator code and fixtures contain
no secrets. Runtime data follows the allowlist below. Exit 0 for inspection means
the observation returned; it does not mean RUNNING, a free lock or safe dispatch.
Exit 0 for a command means its retained SUCCEEDED fact, even if fresh observation
already differs. A REJECTED result is not success merely because it was resolved.

Map the accepted service invalid/path, configuration storage and empty-owner
error types to their matching categories. Service input is INVALID_REQUEST;
service/empty-owner path is UNSAFE_STATE; EmptyOwnerInvalidInput is
INVALID_REQUEST, EmptyOwnerStorageError is CONTROL_STORAGE and
EmptyOwnerSpawnError is SPAWN_FAILED. Known configuration error types retain
the distinctions above. Unexpected ordinary Exception becomes INTERNAL_ERROR
with a fixed message; do not catch BaseException. Error messages are projection
text only and never replace or mutate durable facts. No automatic retry occurs.

## Public Runtime projection

Use explicit allowlist construction, never recursive key removal from a full
internal model dump. Do not expose owner_token or free-form retained reasons.
Reasons are omitted because they can originate in caller-supplied journal data.
This is an operator projection only; existing Python models and schemas remain
unchanged. All timestamps use accepted UTC JSON serialization.

Inspection data has observed_at, observation_atomic=false, runtime_id,
storage_revision, last_generation, recovery_only, owner, start_command,
stop_command, process and lock_status. The fields come from the exact returned
inspection; do not sample again or derive a combined health/readiness verdict.

- owner is null or {runtime_id, generation, process, state, created_at,
  updated_at, finished_at}. Its process is the exact boot_id, pid and
  start_time_ticks identity. The coordination token and reason are absent.
- A command projection is null or {command, outcome, acknowledged_by,
  runtime_state, acknowledged_at}. command contains the complete accepted
  RuntimeCommand JSON data. acknowledged_by is null or {runtime_id, generation}.
  No owner_token or reason is included.
- process is null or {requested_identity, status, observed_identity, observed_at,
  process_state}. requested_identity and observed_identity are the accepted
  process identities (observed_identity may be null); process_state preserves
  the Linux state, including a zombie. status
  preserves MATCH, DIFFERENT_IDENTITY, ABSENT and UNKNOWN exactly. Omit diagnostic.
- lock_status preserves AVAILABLE, CONTENDED or UNKNOWN exactly. A probe can
  provision the fixed lock, and inspection can initialize the Runtime journal;
  do not describe inspection as filesystem-side-effect-free.

Command data has command (the command projection above), registration_receipt
(the accepted RuntimeControlReceipt JSON or null), inspection (the projection
above), wait_status and spawned_candidate. Receipts contain bounded immutable
references, not owner tokens or free-form reasons. Preserve this call's exact
receipt, current observed outcome and c2 wait flag without flattening them into
one success value. Registration does not mean execution; a candidate spawn does
not mean ownership. Observations are separate non-atomic samples and not proof
of process-tree containment or product Runtime readiness.

## Retry and interruption

Keep the exact request document before an action. An absent/broken/oversized
output or a local error after registration does not prove that nothing happened.
A START may have persisted intent and launched its independent empty owner.
A configuration save may have committed. The caller may read/inspect state and
explicitly repeat the exact immutable input; the accepted service/controller
idempotency and original-receipt rules remain authoritative. The operator adds
no transport receipt or cross-store transaction.

Repeating an unresolved START can launch a candidate under the existing c2
rules; this is explicit retry, not a read-only status poll. Never silently repeat
START after timeout, change command identity/deadline/target, infer stop from
caller exit, signal a recorded PID, or mark a command failed after output loss.
Fresh status inspection does not retrieve every historical command. This slice
adds no command-history endpoint; exact retry remains the supported way to
observe that command through the accepted facade. No owner cleanup runs on CLI
exit. RESTART requires separate explicit STOP and START requests.

## Acceptance and ownership

Lead owns this protocol, Git and README/plan/status documents. After independent
decision approval, a worker owns operator.py, focused operator tests and a
separate implementation document. Preserve all accepted models/public exports,
backends, c1/c2/service behavior, lock, dependencies and launcher/HTTP surfaces.
An independent critic reviews the actual implementation and failure boundary.

Required focused evidence: all eight operations through real subprocess entry;
configuration before/during/after a real empty owner; exact revision/snapshot
retry/conflict and scoped missing reads; exact historical command replay,
pending/UNKNOWN/refused outcomes; token/reason omission from every Runtime path;
independent busy/foreign stores; invalid argv/JSON/duplicates/nonfinite/scalars,
escaped models, encoding/depth/byte limits and command binding before state IO;
regular-file/no-follow/FIFO and broken/oversized-output behavior; no import/help
state or execution effects. Use disposable local state and benign processes.
Injected uncertain/error/projection inputs supplement, rather than replace,
the real composition evidence. Assert exit codes and parse complete envelopes.

Run locked sync, focused tests, Ruff lint/format, standard and clean mypy, full
pytest, wheel/sdist, source-external exact-lock installed-wheel CLI/process smoke,
prior public-schema/export compatibility, ASCII/link/diff checks and independent
review. Reuse unchanged service/controller recovery evidence. This protocol-only
change requires decision review and structural checks, not application tests.
M1-05e/f Task submission/dispatch/cancellation, product Roles, UI and live-provider
feasibility remain open even after d2 acceptance.

Independent decision review approved the concrete protocol after inspecting the
accepted service and Runtime model fields. ASCII, relative-link and diff checks
passed. No application test or operator implementation is claimed by this design.
