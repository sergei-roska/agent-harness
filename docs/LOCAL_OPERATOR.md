# Local operator implementation

Status: independently accepted M1-05d2 local command boundary on 2026-10-25, extended with offline
Product owner START/STOP, stopped-owner Attempt reconciliation, catalog settings,
preparation status, and explicit Product manifest and snapshot authoring.
This module is a synchronous CLI facade over the accepted [local control service](LOCAL_CONTROL_SERVICE.md),
[operator protocol](LOCAL_OPERATOR_PROTOCOL.md), and existing Product Runtime resources. Product
catalog and preparation status commands use a separate existing-root facade and do not compose the
Runtime. The original
`runtime-start` and `runtime-stop` operations still control only the empty owner.

## Invocation

Use the supported Python 3.13 environment and installed package:

```sh
python -I -m agent_harness.control_plane.operator --state-root /absolute/owned/root --runtime-id runtime.main OPERATION --input request.json
```

The configuration and empty-owner operations and request fields are defined by
the protocol. Each configuration and command operation takes one complete JSON object through a
regular request file or `--input -`; inspect operations take no document. The
CLI does not repair state roots or modify request files. Only the explicit
`product-runtime-provision` operation creates an absent infrastructure root.
Product catalog settings commands require an already provisioned Product root and
validate its current fixed-store formats and Runtime identity before opening the
catalog existing-only. Import and `--help` are inert.

To register and approve the source-defined Reviewer/Tester v1, run
`python -I -m agent_harness.roles.developer_activation --catalog /absolute/private/catalog.sqlite --actor operator --role reviewer-tester`.
Use the canonical catalog path in an owned directory with mode `0700`. Repeating the command
returns the current approval. After revocation, pass `--expected-events N` with the observed
approval event count. Omitting `--role` selects Developer.

## Product Runtime owner

The Product-specific operations use the existing Product Runtime resources in
the same state root:

```sh
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-runtime-provision
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-repository-save --input repository.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-repository-read --input repository-read.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-profile-stage --input profile.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-profile-read --input profile-read.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-provider-settings-save --input provider-settings.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-provider-settings-read
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-provider-policy-add --input policy-add.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-profile-enable --input profile-enable.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-agent-save --input agent.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-preparation-status --input preparation-status.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-manifest-save --input manifest.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-manifest-read
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-snapshot-build --input snapshot-build.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-snapshot-read --input snapshot-read.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-runtime-inspect
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-runtime-start --input start.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-runtime-stop --input stop.json
```

`product-runtime-provision` is an explicit, offline infrastructure checkpoint
for one absent state-root path. It creates the current empty Product stores,
owner lock, fixed shared directories, and the empty private `developer-tool-bindings`
directory in a private sibling staging directory,
then publishes the complete directory atomically without replacing an existing
target. It does not create a manifest, Project, repository binding, Role, Agent,
profile, credential, Task, or provider configuration. Its response reports
`ready_for_start: false`. Complete the separate, owner-approved catalog and
manifest setup before Product START. Existing roots, including partial roots,
must be handled explicitly; this command never repairs or migrates them.

Each `product-runtime-start` appends the owner child's stderr to
`<state root>/child-logs/<command_id>.log`. The log file (mode `0600`) and its
parent directory (mode `0700`) are created on demand. Existing roots need no
change. On failure, the child writes a bounded exception chain (`Type: message`
lines) or the final owner status before its fixed failure line. The START
response includes `child_log_path` and, if the child exited non-zero, also
`child_start_exit_code` and `child_diagnostic_tail` (the last diagnostic lines).
`product-runtime-inspect` reports `child_log_path` when the START command is
recorded in the Runtime control head.

### Staging a Project and repository

After infrastructure provisioning, the owner can save a roleless Project through
the existing `project-save` operation, then save its explicit repository settings
through `product-repository-save`. For example, create these request files:

```json
{
  "project": {
    "project_id": "project.example",
    "config_revision": 1,
    "name": "Example",
    "workspace_ref": "task-workspace",
    "project_type": "software",
    "instructions": "Project-specific instructions.",
    "enabled_role_ids": [],
    "enabled_agent_ids": [],
    "enabled_plugin_ids": [],
    "enabled_mcp_server_ids": [],
    "enabled_skill_ids": []
  },
  "expected_previous_revision": null
}
```

```json
{
  "repository": {
    "project_id": "project.example",
    "settings_revision": 1,
    "repository_path": "/absolute/path/to/checkout",
    "base_branch": "main"
  },
  "expected_settings_revision": null
}
```

Run the explicit saves and readbacks:

```sh
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main project-save --input project.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main project-latest --input project-read.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-repository-save --input repository.json
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-repository-read --input repository-read.json
```

The repository read request is `{"project_id":"project.example"}`.

The Project request deliberately enables no Role, Agent, extension or profile.
Repository save uses the catalog's settings-revision CAS: a new record uses
revision 1 and an expected revision of null; an update uses the next revision
and the current revision as its expectation. Repeating an identical save returns
`unchanged`; a stale or conflicting revision is refused. The repository path
and branch are validated as settings only; the command does not inspect the
checkout. It does not create a snapshot or manifest, approve or activate a Role,
add an Agent or profile, store credentials, or start a provider. These staged
records are not start-ready. Product START still requires the separate approved
Role, Agent/Profile catalog and manifest setup.

### Staging an inactive Profile

An owner may stage a disabled catalog Profile without adding a Role or Agent.
The stage operation accepts only a record with `enabled: false`,
`allow_credit_use: false`, `credential_ref: null`, and
`account_id_sha256: null`. The catalog's explicit settings revision and expected
revision provide CAS and exact-retry behavior. For example:

```json
{
  "profile": {
    "settings_revision": 1,
    "profile": {
      "profile_id": "profile.codex.home",
      "revision": 1,
      "name": "Codex home",
      "provider_id": "provider.codex",
      "credential_ref": null,
      "shared_quota_id": null
    },
    "profiles_root_ref": "/absolute/product/profiles",
    "enabled": false,
    "allow_credit_use": false,
    "account_id_sha256": null
  },
  "expected_settings_revision": null
}
```

The read request is `{"profile_id":"profile.codex.home"}`. The root reference
is stored as a contract value only: staging and readback do not create or inspect
it, read native auth files, provision credentials, observe quota, or start a
provider. The read command returns only staged records with the same inactive
fields. A disabled Profile is refused when building a Task snapshot. These
commands do not enable the Profile, add a Role or Agent, create a snapshot or
manifest, or make the Product root start-ready.

### Provider settings, Developer policies, Agents and Profile enable

These commands replace the one-off helpers a first live setup needed. They print one
JSON envelope and never call a provider.

`product-provider-settings-save` creates `product-provider-runtime.json` (mode 0600,
atomic no-replace). The request is `{"settings": {...}}` with the same settings object
the file format holds (`codex_binary`, `profiles_root`, `path`, `busctl_binary`,
`scope`, `client_limits`, optional `developer_policies`); the command adds the format
and provider identity. An exact retry returns `unchanged`; different existing settings
are refused (exit 4) and never replaced.

`product-provider-settings-read` takes no input file and returns the exact settings file's
`settings_sha256` and each Developer policy's Project ID, snapshot ID, and `sha256`.

`product-provider-policy-add` appends one Developer policy. The request is
`{"policy": {...}, "expected_settings_sha256": "<digest>"}` where the digest is the
current `settings_sha256` from `product-provider-settings-read` or the previous save
or add response. It is refused (exit 4)
when the digest is stale, the file changed during the update, or a policy for the same
`(project_id, snapshot_id)` pair already exists. Both commands run the existing
provider-settings loader on the result before publishing and report `settings_sha256`
and each policy `sha256`. Use the policy `sha256` from `product-provider-settings-read`
or the previous save or add response as `expected_developer_tool_policy_sha256` in
`product-snapshot-build`.

Both commands also refuse any executable that Codex recovery capsule capture would
refuse: `codex_binary` (resolved), `busctl_binary`, `scope.systemd_run`,
`scope.systemctl` and `scope.env_binary` must be canonical paths without symlinks,
regular files with link count 1, safe execute permissions, owned by root or the
current user. A refusal exits 2 with `data: {"field": "scope.env_binary"}` naming the
setting. The rule is `capture_executable_identity` in
`providers/codex/recovery_capsule.py`, shared with capsule capture.

`product-agent-save` takes `{"agent": <CatalogAgent>, "expected_previous_revision":
null | n}` and stores the Agent with the catalog's revision CAS (a new Agent is
revision 1 with null; an update is revision n+1 with expected n). The response carries
`result` (`created`, `updated` or `unchanged`) and the stored `agent` read back. The
Role revision and Profile must already exist.

`product-profile-enable` takes `{"profile_id": "..."}` and runs the same code as the
Product API enable action. It is refused (exit 4, `PRODUCT_PROFILE_REFUSED`, with
`data: {"refusal": "<code>"}`) unless the credential is ELIGIBLE, and while the profile
is in use or the Product Runtime owner is active. It never changes credit use.

`product-repository-save` also creates or verifies the Project's directories
(`projects/<sha256(project_id)>/{workspaces,workspace-records,git-home}` and
`runner-locks/<project_id>`, mode 0700, no replacement) after the catalog write and
reports `project_directories` as `created` or `verified`. A retry of an unchanged save
repeats the check, so an interrupted setup is completed by running the step again.

### Inspecting Product preparation status

`product-preparation-status` reads one requested Project, its repository settings,
enabled Role and Agent catalog facts, selected Profile catalog facts, and the
manifest binding. Its request accepts a required `project_id` and up to 16
explicit `profile_ids` (use these to include staged Profiles not referenced by
an Agent). It does not return instructions, Profile root paths, credential
reference values, account hash values, or provider configuration. For a selected
Profile it reports only whether those two values are set. Profile home and
authentication state are not read.
For example:

```json
{"project_id":"project.example","profile_ids":["profile.codex.home"]}
```

The result reports missing and unknown inputs and always sets
`startup_readiness` to `NOT_ASSESSED`. A valid manifest, approved Role, or
enabled Profile in this report does not establish that Product START will
succeed. Provider availability, credential usability, quota, repository
checkout state, snapshot discovery, and full Product startup validation remain
unchecked. The configuration database opens existing-only and read-only against
the identity captured during Product root validation; a missing or replaced
file is refused without initialization.

### Authoring the Product Runtime manifest

`product-manifest-save` accepts the strict manifest format and Runtime identity
already required by Product START. For every binding it checks that the Project
exists, the Project already enables the Role ID, and the latest catalog Role
revision is PRODUCT and approved. It does not create or change Projects, Roles,
Agents, Profiles, approvals, snapshots, or provider settings. Example:

```json
{
  "manifest": {
    "format": "agent-harness-product-runtime-v1",
    "runtime_id": "runtime.main",
    "projects": [
      {"project_id": "project.example", "role_id": "role.example"}
    ]
  }
}
```

Save creates `product-runtime.json` only when absent, using an atomic no-replace
publish. An exact retry returns `unchanged`; a different existing manifest is
refused without overwrite. `product-manifest-read` takes no input and uses the
existing safe manifest loader. These commands do not claim start readiness:
Product START still performs full resource validation, including Agent,
repository, Profile and execution-basis eligibility.

### Building a Product snapshot

Catalog enablement refusals carry `data.refusal` with one of four codes:
`PROFILE_NOT_ENABLED`, `ROLE_NOT_APPROVED`, `DEFINITION_TEST_ONLY`, or `ENABLEMENT_REFUSED`.

`product-snapshot-build` wraps the existing catalog snapshot builder for an
already provisioned Product root and an existing Project. The request names
the exact Project and non-empty Agent ID list, supplies the immutable snapshot
ID and timestamp, and embeds the selected global instruction bundle:

```json
{
  "project_id": "project.example",
  "agent_ids": ["agent.example"],
  "global_instructions": {
    "bundle_id": "global.example",
    "revision": 1,
    "text": "Harness-owned global instructions."
  },
  "snapshot_id": "snapshot.example",
  "created_at": "2026-10-25T08:00:00Z"
}
```

Every Agent named in `agent_ids` must use an enabled Profile or the build is
refused with `data.refusal` set to `PROFILE_NOT_ENABLED`.
Every selected Agent, its PRODUCT Role revision, and its already-enabled
Profile must exist and satisfy the catalog's current rules. The operation
approves no Role, enables no Profile, adds no Agent, and reads no Profile home,
authentication file, credential, or quota. It does update
the Project revision when the selected enabled Role/Agent set or fixed
`task-workspace` binding changes. Review the returned snapshot and provenance
before proceeding to manifest authoring.

Developer policy pinning is an explicit opt-in. Add
`expected_developer_tool_policy_sha256` with the expected lowercase SHA-256 to
the build request. The operator safely reads the existing
`product-provider-runtime.json`, resolves a policy for exactly the requested
Project and snapshot, and requires its codec-computed digest to equal the
expected digest. This reads settings only; it does not call a provider. If the
field is omitted, a matching settings policy is not pinned. The existing builder
validates the policy against the selected
Project/snapshot and approved Developer Role/Agent before any catalog or
configuration writes. The response includes only the policy digest inside the
snapshot, never policy or settings content; this pin does not create grants,
activate a Role, or authorize Developer execution.

The settings observation and snapshot writes are not atomic. Settings can
change after the last revalidation and before the builder persists the snapshot;
the snapshot may then contain the explicitly requested historical digest. The
existing runtime Developer grant gate refuses when the current exact
Project/snapshot policy digest is absent or changed. Product live composition
does not yet wire that gate, so this command does not establish live execution
eligibility or an atomic source-to-snapshot binding.

The builder writes provenance first, then the Project revision, then the
snapshot. An interruption can leave provenance without the other records; an
exact retry completes that sequence when the catalog and Project inputs remain
unchanged. If either head changes after provenance is recorded, the immutable
provenance key can block another build with the same snapshot ID; inspect the
stored state, then use a new snapshot ID for current facts instead of changing
content under the old ID. In particular, a Project CAS race after the provenance
write can leave an orphan provenance record, and retrying that ID can conflict.
A conflicting snapshot ID or a changed Project/catalog head is refused rather
than overwritten. The command reports each write result and is not a readiness
check.
`product-snapshot-read` accepts `project_id` and
`snapshot_id` and returns the snapshot only when its digest and provenance
claims verify against the current catalog. Generic `snapshot-read` does not
perform this Product provenance check.

Product START defaults to `FIXED_FAKE_V1`. The explicit `--live-codex` option
is available only on `product-runtime-start` and selects the owner-pinned
`CODEX_PROCESS_BOUND_V1` composition, which accepts only the owner-configured
Codex binary from the provider settings (resolved once to its real path). Replaying a live START requires the same option
and the exact same immutable request. STOP does not need a provider selector.
`product-snapshot-build` can project explicitly selected existing Agents and
their already-approved Roles into the Project's enabled set. `product-agent-save`
creates Agent definitions; no command approves a Role, repairs, or
migrates Product resources. START targets
the inspected `last_generation`; STOP targets the current owner generation.
Inspect is a non-atomic observation. An absent or unresolved command response
does not prove non-persistence; retry only the same request.

The live selector makes a live-capable composition available to the owner. It
does not grant separate live-use or spending authorization and does not close
the outstanding live-admission, process-containment, or recovery gates. The
offline CLI checks below do not invoke a provider or dispatch a Product Task.

While the live owner is finishing a Run or writing the Task store,
`POST .../tasks/<task_id>/review` can return `409` `review_busy`. Retry the
request unchanged after a short wait. This is safe because an exact repeated
decision is replayed. `scripts/live/api.py` retries a review automatically
(6 tries, 20 seconds apart).

## Product Attempt reconciliation

Reconcile one UNKNOWN Attempt only after inspecting that the Product owner is
cleanly STOPPED:

```sh
uv run --locked python -I -m agent_harness.control_plane.operator --state-root /absolute/product/root --runtime-id runtime.main product-attempt-reconcile --input reconcile.json
```

The JSON object has exactly these required fields:

```json
{"project_id":"project.example","task_id":"task.example","run_id":"run.example","attempt_id":"attempt.example","reason":"The operator reviewed the unknown effect and chose to record this outcome."}
```

The command records an explicit USER reconciliation decision for that exact
Run and Attempt. The Run ID is rechecked under the owner lock before mutation,
so an old request cannot target a later Run that reuses the Attempt ID. It
requires the owner process to be absent or a different identity.
FIXED_FAKE_V1 uses its no-provider-process boundary. CODEX_PROCESS_BOUND_V1
requires fresh evidence that the exact invocation's process-use scope is
PROVEN_EMPTY; if the scope is active or unknown, the command refuses without
stopping a process. Unsupported execution bases, a recovery-only owner, or a
Task that is not RECOVERING are refused. The operation does not call `run()`,
start the Runtime, or dispatch/resume the Task. The Task remains RECOVERING;
any subsequent Product START is a separate operator decision.

The Product Task API exposes the same decision at
`POST /api/v1/product/projects/{project_id}/tasks/{task_id}/attempts/{attempt_id}/reconcile`.
Its body requires the displayed `run_id` and a non-empty `reason`. Product Task
details ask for that reason and explicit confirmation. A refusal leaves the
decision unresolved; refresh Task details before deciding again.

Responses are one compact ASCII JSON envelope on stdout. Exit codes preserve
input errors (2), missing reads (3), configuration conflicts (4), local/storage
errors (5), unresolved commands (6), and rejected/failed commands (7). Runtime
responses are explicit allowlist projections; they omit owner tokens, retained
reasons, and process diagnostics. Inspection fields remain separate
non-atomic observations.

Configuration and Runtime storage remain independent. A failed or absent CLI
response does not prove that a write or command did not persist; retry only by
explicitly submitting the same immutable request, subject to the service's
idempotency rules. In particular, an unresolved START can launch an owner
candidate on an explicit retry.

## Verification evidence

The following checks passed on the implementation source:

- `uv sync --locked`
- `uv run --locked pytest -q tests/unit/test_local_operator.py`: 24 passed.
- `uv run --locked ruff check .` and
  `uv run --locked ruff format --check .`.
- `uv run --locked mypy src tests` and
  `uv run --locked mypy --no-incremental src tests`: 77 source files each.
- `uv run --locked pytest -q`: 915 passed.
- `uv build --wheel --sdist --out-dir dist`.
- A source-external installed-wheel smoke from `/tmp` completed inspect, START,
  and STOP with the installed package. All 45 applicable locked runtime
  distributions matched the pins exported from `uv.lock`.
- Public compatibility comparison against the supplied baseline: 68 schemas
  and 147 exports across four modules unchanged.
- ASCII, local-link, and whitespace checks passed.

An earlier full-suite run had one transient failure in the unchanged
`test_sqlite_contention_exits_through_bounded_recovery` test; its isolated rerun
passed, and the final full suite passed. The installed-wheel smoke itself did
not access native homes, credentials, networks, or providers. Existing
service/controller recovery evidence is reused because their sources and
contracts are unchanged.

Independent review verified the concrete protocol, real process composition,
exact retry/output-loss behavior and public projection. A separately reviewed
test-only c2 contention-release stabilization passed 38 c2 tests and deterministic
SQLite probes; no product source changed in that stabilization. Its integration
reuses the final operator full-suite evidence plus those focused test checks.
