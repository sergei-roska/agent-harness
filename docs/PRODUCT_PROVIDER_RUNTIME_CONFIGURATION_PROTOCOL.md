# Product provider-runtime configuration protocol

Status: accepted design after independent architecture review on 2026-11-07. The strict loader,
parent-child binding, active-generation revalidation, Product RecoveryCapsuleV2 capture, immutable
format-4 retention, and ClaimStart digest binding are implemented offline. The fixed Product child
remains fake-only. A separate code-owned `FIXED_FAKE_V1` marker permits no-provider recovery when
settings are absent; it grants no Codex adapter, systemd, live provider, model, account, paid, or
external-action authority.

## Purpose and boundary

The fixed Product child currently has no explicit source for the Codex composition inputs needed by
the accepted process-boundary and recovery-capsule protocols. The v1 `product-runtime.json` is
deliberately limited to Runtime ID and Project/Role bindings. It remains byte-for-byte unchanged
and cannot select a provider or supply provider settings.

This protocol adds an optional, separate `product-provider-runtime.json` in the dedicated Product
state root. It supplies only bounded, explicit Codex process settings. Its presence or validity is
not dispatch authority. Product Runtime continues to construct only the fake adapter until later
Role approval, action and spending enforcement, verified billing, process containment, current
quota evidence, and separate live authorization are complete.

## File and exact settings

The file is pre-provisioned. Startup never creates, repairs, migrates, or rewrites it. The strict
UTF-8 JSON record is limited to 65536 bytes, rejects duplicate and unknown fields, and uses this
exact top-level shape:

```json
{
  "format": "agent-harness-product-provider-runtime-v1",
  "provider_id": "provider.codex",
  "settings": {
    "codex_binary": "/absolute/path/to/codex",
    "profiles_root": "/absolute/path/to/profiles",
    "path": "/usr/bin:/bin",
    "busctl_binary": "/usr/bin/busctl",
    "scope": {
      "systemd_run": "/usr/bin/systemd-run",
      "systemctl": "/usr/bin/systemctl",
      "env_binary": "/usr/bin/env",
      "launcher_path": "/usr/bin:/bin",
      "runtime_dir": "/run/user/1000",
      "cgroup_root": "/sys/fs/cgroup",
      "command_timeout": 10,
      "stop_timeout": 10,
      "kill_wait": 5,
      "join_timeout": 10,
      "poll_interval": 0.02
    },
    "client_limits": {
      "max_line_bytes": 1048576,
      "stderr_ring_bytes": 65536,
      "max_buffered_notifications": 256,
      "max_pending_calls": 256,
      "max_abandoned_calls": 1024,
      "max_concurrent_server_requests": 32,
      "default_call_timeout": 30,
      "handshake_timeout": 30,
      "server_request_timeout": 60,
      "close_grace": 5,
      "term_wait": 5,
      "kill_wait": 5,
      "exit_drain": 0.5
    },
    "developer_policies": []
  }
}
```

`settings` has an exact serialization of the `CodexRunnerSettings` process inputs (`codex_binary`,
`profiles_root`, `path`, `scope`, and `client_limits`), with `busctl_binary` added
for the exact-user-unit recovery observer. The exact nested fields and validation bounds are those
of the current `ScopeSettings` and `ClientLimits` contracts. Every field is required in the file,
including `runtime_dir`; parser defaults do not replace absent file values. An optional
`developer_policies` array accepts at most 32 exact version-1 Developer policy objects; absence
produces an empty tuple. Entries must have unique Project/snapshot identities and use the exact
fields and types encoded by `DeveloperToolPolicy.policy_json`. The inverse codec rejects duplicate
keys, unknown fields, noncanonical policy encodings, booleans or scalar coercion, and keeps integer
and floating-point command timeouts distinct (`5` and `5.0` produce different policy digests). This
checkpoint only validates and retains these records in the settings observation. It does not create
`DeveloperControlSettings`, approve or activate a Role, grant tools, or enable execution. The
records are not passed as `CodexRunnerSettings` process inputs. The optional `developer_control`
setting remains forbidden. Runtime UID and username remain code-owned and are not configurable in
this file.

The explicit offline fixture can construct a `ProductProviderRuntimePolicyGrantReader` from one
loader and its exact immutable observation. Every Project/snapshot lookup revalidates that same
observation, reloads the pinned source, and requires the parsed exact-key policy digest to match the
pinned observation before returning it. Missing keys return no digest; file changes, removal,
invalid content, symlink replacement, atomically replaced files, and incoherent parsed observations
fail closed. The reader never adopts a replacement observation. Only the private
`ProductOfflineComposition` test seam and the pinned `ProductLiveCodexComposition` accept this
reader (MASTER_PLAN section 363); normal Product Runtime composition and operator paths remain
unwired.

Each policy entry is an object with the same exact fields as the canonical `policy_json` value. An
empty default-deny policy has this shape:

```json
{
  "commands": [],
  "developer_write_protection_version": 1,
  "files": {
    "denied_read_paths": [],
    "protected_write_paths": [],
    "read_prefixes": [],
    "write_prefixes": []
  },
  "policy_version": 1,
  "project_id": "project.example",
  "snapshot_id": "snapshot.example"
}
```

For the Codex process-setting fields above, every string is nonempty ASCII of at most 4096 bytes
and contains no NUL. Their path values are absolute and contain no `..` component. An optional legacy
`cli_version` key is accepted and ignored; the file is never rewritten, so its digest stays valid.
`codex_binary` is resolved once to its real path when the settings load. All duration values are finite and in
`(0, 3600]` seconds, except `poll_interval`, which is in `[0.001, 60]`. Client integer bounds are
exact: `max_line_bytes` and `stderr_ring_bytes` are in `[1, 16777216]`; `max_buffered_notifications`
is in `[1, 4096]`, and their product is at most `1073741824`; `max_pending_calls` and
`max_abandoned_calls` are in `[1, 4096]`; and `max_concurrent_server_requests` is in `[1, 256]`.
JSON integer fields reject booleans and floats.

Developer policy values use the field-specific `WorkspaceFilePolicy` and `CommandSpec` contracts:
workspace file prefixes are canonical relative paths; executable and working-directory paths are
absolute and canonical; runtime roots are restricted by `CommandSpec`; and command arguments may
be empty or Unicode but cannot contain NUL. The complete provider settings file remains bounded to
65536 bytes.

Runtime roots are mounted read-only into the command sandbox. Besides `/usr`, `/lib` and `/lib64`,
an owner policy may name a toolchain directory strictly under
`<home>/.local/share/agent-harness/runtimes/` or `/opt/` (for example a Python copy with a venv
holding ruff and mypy). Before every run the sandbox refuses such a root unless it and each
ancestor is a directory owned by root or the owner and not group or other writable, and its tree
holds no credential store names (`auth.json`, `.ssh`, `.codex` and the like), no sockets, FIFOs or
device nodes, and no other mounted file system. A refusal fails that command only.

Profile IDs and Project/profile membership do not come from this file. A later Codex composition
must derive them from validated Product catalog/configuration records and require each selected
profile's provider ID and `profiles_root_ref` to match these settings. The accepted generation
capsule must retain the resulting exact membership and physical identities before a claim can
authorize recovery.

For a configuration-backed Product START, membership is derived from the configured manifest
Projects, each Project's manifest Role, enabled Project Agent IDs, the latest approved PRODUCT
Role revision, PRODUCT Codex Agents pinned to that revision, and enabled Codex CatalogProfiles.
Every selected profile must have provider ID `provider.codex` and an exact `profiles_root_ref`
match to `settings.profiles_root`. If this selection produces no Project/profile membership,
startup fails before CLAIM_START; an empty capsule is invalid and must not be synthesized. If the
provider-runtime file is absent, no capsule is captured and ClaimStart retains no capsule digest.
New fixed Product claims still retain the code-owned `FIXED_FAKE_V1` execution basis. That marker
is not configurable and does not enable Codex or systemd behavior.

The record has no credentials, arbitrary environment map, Python import path, provider object name,
adapter selector, credit-use switch, Role definition, or dispatch setting. Unknown fields fail
closed so the file cannot acquire authority through forward-compatible parsing.

## Path, metadata, and digest binding

The parent and child read the exact file using bounded no-follow operations. Validation rejects
symlinked path components, non-regular files, hard links, wrong ownership, group/world write
permissions, duplicate JSON keys, non-UTF-8 input, unsupported fields, overlong values, and file
identity changes during the read. The file must be owner-readable. The canonical path and exact
bytes are pinned; whitespace or key-order changes count as a new file version. The content digest
is SHA-256 over the exact bytes.

Every new parent launch passes one required `--provider-runtime-digest` argument. Its value is the
literal `ABSENT` when the file was absent at pin time, or the lowercase SHA-256 digest when it was
present and valid. The child independently confirms file presence and digest before opening or
migrating Product stores, any CLAIM_START, or Task discovery. Add/remove/change races, invalid
files, and parent-child version mismatch fail closed.

The provider-runtime digest is a separate Product launch binding. It is not added to
`product_runtime_resource_digest`, the fixed resource digest payload, or the v1 manifest. Existing
fixed-resource digest bytes and all `EMPTY_OWNER_ONLY` and `FIXTURE_DISPATCH` serialized bytes stay
unchanged. Older software remains fake-only; a new parent and child must agree on the required
argument before startup.

## Active generation checks and recovery

The child retains the validated immutable settings and file identity. It revalidates them under the
same `GenerationDispatchHandoff` fence used for each adapter handoff. If the file changes,
disappears, becomes unreadable, or no longer passes strict validation, the child durably records
`RECOVERY_REQUIRED`, cancels current work, refuses later handoffs, and awaits the current visit's
drain before exiting with an unresolved result. It never rewrites `RECOVERY_REQUIRED` to
`STOPPING` or claims `STOPPED`; an external STOP may resolve as UNKNOWN while recovery is required.
Failure to persist the recovery record still refuses handoff and requires the established
drain/recovery path.

An abandoned generation with a retained capsule digest is recovered only after loading its own
exact capsule bytes; the current provider-runtime file cannot reconstruct them. A capsule-less
generation is recoverable only when its retained `FIXED_FAKE_V1` owner marker proves the fixed
fake-only composition. Legacy capsule-less owners without that marker remain fenced. Missing or
mismatched retained capsule bytes keep recovery fenced.

## Durable capsule binding

The parent-child launch digest pins the exact settings during one child process lifetime. It is not
stored in owner history, so it cannot by itself bind a capsule after a failed claim or owner crash.
The existing capsule also does not encode every Codex process setting: in particular,
`CodexRunnerSettings.path` is distinct from the recorded `ScopeSettings.launcher_path`. A changed
app-server PATH could therefore produce the same candidate-generation capsule bytes and appear to
be an exact immutable-store retry.

The optional lowercase SHA-256 field `provider_runtime_digest` is implemented in `RecoveryCapsuleV2`
and its offline capture helper. The field is omitted from canonical serialization when absent,
preserving all existing v1/v2 capsule bytes and digests. A new Product capsule captured while the
provider configuration file is present must set the field to the exact digest from the same
validated configuration observation used to derive its settings. Before storing/reusing the
candidate capsule and before `CLAIM_START`, require its field
to match the launch binding's provider-runtime digest, as well as its Runtime ID and candidate
generation. A hexadecimal digest must match exactly; `ABSENT` matches only an omitted field. Omit
the field when absent and reject explicit JSON null so existing canonicalization stays unique.
This binds every exact configuration byte, including app-server PATH, without adding configuration
secrets or another database schema.

An orphan capsule without this field, or with a different digest, cannot be reused for a
configuration-backed claim. Keep legacy capsules readable for audit, but they cannot establish the
exact configuration of a new generation. The immutable capsule store may return an exact existing
payload; it must never overwrite a different payload for the same candidate key. If the digest or
any captured physical identity differs, fail closed until a separately accepted orphan-retirement
protocol exists. The field is optional and omitted when configuration is absent, preserving
legacy canonical bytes; absent configuration continues to construct only the fake adapter.

The Product startup path captures RecoveryCapsuleV2 from the exact immutable validated provider
settings observation and candidate generation, including the exact provider-runtime digest and the
accepted cgroup-v2 profile-scope inventory capability. Runtime UID and username are code-owned.
Capture verifies physical identities without creating or repairing paths, retains exact canonical
bytes through the format-4 invocation capsule store, and passes the returned digest into ClaimStart.
Exact byte retries reuse the existing capsule. Changed settings or physical identities conflict
without overwriting an orphan. Provider settings and capsule identities are revalidated before
ClaimStart; a configuration change during capture leaves the START unclaimed.

This capture alone grants no Codex ProcessBoundary, process-bound abandoned-generation recovery,
dispatch, or provider execution authority. The separate `FIXED_FAKE_V1` owner basis grants only the
code-owned no-provider proof only for interrupted invocations whose retained request identity and
Attempt lineage match the fixed fake adapter. The fixed Product child remains fake-only. Changed
settings or physical identities for an orphan candidate remain fenced until a separately accepted
orphan-retirement protocol exists.

Offline implementation evidence: focused Product resource factory/resources, RecoveryCapsule, and
format-4 invocation-store tests pass 185 cases; the final Product capture selection passes 7 cases.
The focused checks cover absent-config ClaimStart, selected Codex membership and digest retention,
empty membership and profile-root refusal, exact orphan retry, changed-settings and changed-identity
conflicts without overwrite, configuration change during capture, and no creation of profile
paths. They also verify the fixed-resource digest remains unchanged. Scoped Ruff lint/format and
full `uv run --locked mypy src tests` pass. The full repository test suite and all live provider
operations were not run.

## Acceptance criteria

- Strict parsing and bounded no-follow reads reject malformed, unsafe, replaced, or unsupported
  configuration without creating or repairing resources.
- Parent and child agree on `ABSENT` or the exact content digest before any owner mutation, Task
  scan, or claim; add/remove/change races fail closed.
- Existing manifest-v1 parsing, fixed-resource digest bytes, and fixture/empty-owner payload bytes
  remain unchanged.
- Active-generation revalidation runs inside the generation handoff fence, durably fences changed
  settings, cancels and awaits active-work drain, and never falsely confirms STOPPED. An external
  STOP may resolve UNKNOWN while recovery is required.
- Provider settings do not select an adapter or grant Codex process-bound recovery authority. The
  separate `FIXED_FAKE_V1` owner marker grants only the code-owned no-provider proof for verified
  fixed-fake invocations; Product composition stays fake-only until separately gated.
- Configuration-backed startup requires a nonempty selected Project/profile membership and fails
  before ClaimStart for missing membership, disabled/wrong-provider profiles, or profile-root
  mismatch. Absent configuration retains no capsule digest.
- Candidate capsule capture and immutable format-4 storage bind the exact settings digest and
  physical identities. Exact retries are byte-identical; changed settings or identities cannot
  overwrite an orphan, and configuration is revalidated before ClaimStart.
- Focused parser, binding, race, compatibility, generation-fence, and fake-only composition checks
  pass, followed by independent review of the shared launch and recovery boundary.
