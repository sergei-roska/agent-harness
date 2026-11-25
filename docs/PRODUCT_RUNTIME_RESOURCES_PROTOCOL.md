# Product Runtime resource and binding protocol

Status: accepted design. The strict manifest loader, fixed path derivation, Product-only Project
workspace namespace, existing-store factory, fake-only Project/Role runner construction, and
generation-persisted fixed-resource digest are implemented. An explicit `product-runtime-provision`
operator checkpoint creates empty fixed infrastructure only at an absent target; Project, catalog,
Role, Agent and manifest authoring remain separate and are not made start-ready by provisioning.
The parent computes the digest from safe metadata reads without opening the nine non-control stores;
the child compares it with opened resources before CLAIM_START. The Product submission queue,
Task-resume store, and cancellation intent store are included in this fixed set and opened through
existing-only constructors. Runtime open does not initialize or consume these queues. The
Product fixed-resource digest is v4 and binds all ten stores when the optional Developer ledger
directory is absent. New infrastructure provisioning creates the private
`developer-tool-bindings` directory with exact mode `0700`. Existing-root startup never creates it:
when present, parent and child bind its physical device/inode/owner/mode in a tagged v5 digest, independently of the
provider policy list or grants. Legacy v4 bytes remain unchanged when the directory is absent.
Product Runtime reconstruction requires all fixed directories to exist and never repairs or creates
them. The control-only command service, child START handshake,
fake-only owner loop, process entrypoint and parent controller are implemented. Product Task
workspace identity, the bounded abandoned-generation recovery scan, and the Product-only
`FIXED_FAKE_V1` execution basis are implemented. New fixed fake-only owners may use a code-owned
empty provider-process proof only for interrupted invocations whose durable request identity and
Attempt lineage match the fixed fake adapter. Legacy unmarked owners, foreign or unknown
invocations, and future process-bound generations remain fenced without their required evidence.
Restart acceptance and M2 remain open. This protocol does not complete M2.

The accepted [provider process-boundary protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md)
defines exact systemd unit journaling and process containment. Product generation capsule capture
and ClaimStart binding are implemented, but process-use journaling, ProcessBoundary integration,
and abandoned-generation process recovery remain open; the fixed Product child remains fake-only.

The accepted [Product provider-runtime configuration protocol](PRODUCT_PROVIDER_RUNTIME_CONFIGURATION_PROTOCOL.md)
defines a separate optional Codex settings file. Its strict offline loader, parent-child digest
binding, and active-generation handoff revalidation are implemented and independently reviewed.
The binding does not change the v1 manifest or enable live composition. A
configuration mismatch fences the generation, cancels and drains current work, and retains
`RECOVERY_REQUIRED`; it does not claim `STOPPED`. The fixed Product child remains fake-only.
Before ClaimStart, Product startup derives enabled Codex Project/profile membership from read-only
configuration and catalog records, captures and physically verifies a V2 capsule, and retains it
immutably in the format-4 invocation store. ClaimStart retains its exact digest and the
`FIXED_FAKE_V1` basis; provider settings and physical identities are revalidated before the claim.
Missing configuration keeps the capsule digest absent. Present configuration with no valid selected
membership fails before ClaimStart. These paths remain fake-only and provide no Codex ProcessBoundary
or systemd authority.

## Goals and boundaries

The accepted Product Runtime scheduler is a library over explicit Project bindings. A detached
owner process must reconstruct the same bindings and store composition after the request that
started it has ended. Inputs must come from bounded Harness-owned configuration; the child must
not discover Projects, Roles, profiles, credentials, executables, CLI homes, or state locations
from the host.

This first resource slice is offline-only. It uses the fake adapter and an explicit fake quota
observer. It cannot select Codex or another live provider through a manifest, command, environment
variable, catalog row, or fallback. Live composition remains gated on Role approval, action and
spending enforcement, verified billing, process containment, current quota evidence, and separate
live authorization.

The Product Runtime uses an explicit dedicated state root. It never reuses an
`EMPTY_OWNER_ONLY` or `FIXTURE_DISPATCH` control root, and it does not adapt the fixture owner.
The control store is always constructed with the exact `PRODUCT_DISPATCH` mode by code.

## Manifest format

The owner reads one pre-provisioned `product-runtime.json` in its dedicated state root. It does
not create, repair, migrate, or rewrite the manifest on startup. The UTF-8 JSON document is limited
to 65536 bytes, rejects duplicate or unknown fields, and has this exact shape:

```json
{
  "format": "agent-harness-product-runtime-v1",
  "runtime_id": "runtime.local",
  "projects": [
    {"project_id": "project.alpha", "role_id": "role.developer"}
  ]
}
```

`projects` contains 1 through 16 entries. Project IDs and Role IDs are strict `OpaqueId` values;
Project IDs are unique. Each entry binds exactly one Role identity to one Project. The role must
resolve to an approved PRODUCT catalog revision and agree with each Task's pinned snapshot before
the runner can be called. A manifest does not approve, activate, or change a Role. Offline tests
may use test-only catalog Roles only through an explicit in-process test opt-in; the manifest
cannot enable that exception and no live composition accepts it. TaskStore pagination remains
Project-scoped, and Task IDs may repeat in different Projects.

There are no manifest fields for paths, accounts, profile IDs, credentials, binaries, environment
variables, provider selection, credit use, approval policy, or dispatch mode. Resource paths are
derived from the dedicated state root by the versioned factory. Unknown keys fail closed so a
future provider or permission feature cannot be enabled by forward-compatible parsing.

The loader pins the exact manifest bytes and file identity in the owner process; whitespace or key
ordering changes count as a new version. It checks both before each scheduler turn. The
generation's `GenerationDispatchHandoff.generation_is_active` callback also revalidates the
manifest while holding the same lock used for adapter handoff and STOP. If it detects a changed,
replaced, unreadable, or malformed manifest, it durably records `RECOVERY_REQUIRED` and signals
cancellation before it returns false. If the recovery record cannot be committed, the callback
still refuses that handoff and cancellation drains the current call; the owner cannot acknowledge
STOPPED or start another generation until recovery evidence is available. This per-handoff check
is required because one ProductRunner call can start multiple Attempts. A later generation may use
a newly validated manifest only after the previous generation has completed the accepted recovery
path.

## Fixed resource layout

The resource factory derives every path from the explicit dedicated state root. Version 1 uses:

- `runtime-control.sqlite` opened in `PRODUCT_DISPATCH` mode;
- `configuration.sqlite` for Project revisions and pinned snapshots;
- `product-catalog.sqlite` for Roles, Agents, profiles, repository settings, limits and provenance;
- `tasks.sqlite` in TaskStore format v2;
- `execution.sqlite` for Product Run bundles;
- `invocations.sqlite` opened with `format_version=2` for Product provider invocation receipts;
- `artifacts.sqlite` for verified artifact bytes; and
- fixed `runner-locks`, `runner-quota-waits`, `projects`, and workspace directories.

The factory opens only files whose exact format identities are supported. It refuses symlinks,
unsafe ownership or permissions, foreign format IDs, incompatible mode metadata, missing required
stores, and legacy TaskStore formats. It never implicitly migrates TaskStore v1. Provisioning and
the explicit v1-to-v2 migration remain separate operations. The fixed `runtime-owner.lock` is held
for the owner's entire active generation.

One dedicated state root is one Runtime identity. The configured Runtime ID must exactly match
both the manifest and the immutable Runtime control store identity. Resource files are not
auto-created by the owner process; an incomplete root is reported as a sanitized startup failure.

## Infrastructure-only provisioning checkpoint

The owner-only `product-runtime-provision` command accepts an explicit absolute state-root path
whose parent already exists and is owned by the current user without group/other write permission.
The target must not exist. Provisioning builds the ten current empty SQLite stores,
`runtime-owner.lock`, fixed shared directories, and the empty private `developer-tool-bindings`
directory in a private sibling staging directory, validates their formats and
modes, then publishes the directory with an atomic no-replace rename. A failure before publication
removes only that private staging directory. An existing target is refused without inspection,
repair, migration, or writes.

This checkpoint does not write `product-runtime.json`, Project or repository records, Role or Agent
records, profiles, credential references, Tasks, or optional provider-runtime settings. It launches
no provider and returns `ready_for_start: false`. START remains refused until the owner separately
authors the Project/catalog bindings and manifest, including an individually approved PRODUCT Role.
The owner process and `open_existing()` remain existing-resource-only.

## Fixed resource provenance

The parent pins a versioned SHA-256 digest for each new Product generation. The canonical compact,
sorted ASCII JSON payload binds the state-root device/inode; exact manifest device/inode/byte digest;
all ten fixed database device/inodes; owner-lock device/inode/owner/mode; all pre-provisioned
fixed directory device/inode/owner/mode values; Runtime ID; sorted explicit Project IDs;
`PRODUCT_DISPATCH`; and binding format version 4. Filesystem identity values are bounded unsigned
64-bit integers. If `developer-tool-bindings` exists with exact mode `0700`, binding format 5 adds its physical
device/inode/owner/mode and uses `agent-harness-product-fixed-resource-v5`; otherwise the exact v4
payload and `agent-harness-product-fixed-resource-v4` digest are preserved. The ten stores
are control, configuration, Product catalog, Tasks, execution, provider invocations, artifacts,
`product-submissions.sqlite`, `product-task-resumes.sqlite`, and
`product-task-cancellations.sqlite`.

The optional ledger directory is inspected read-only by existing-root parent and child startup.
Its presence and physical identity are independent of the provider-settings policy list, so policy
grant changes cannot silently alter the resource set. A changed presence state, replacement, or
unsafe metadata or a mode other than `0700` refuses. When the resource carries this pin, private
offline Developer settings must use this fixed path, and the broker rechecks the expected identity
before and after awaited catalog/grant reads at permission boundaries, including after command
input copying and before cached output. Explicit fixture settings with no launch pin keep their prior
caller-supplied path behavior. No live Developer wiring is added.

The parent gathers those identities with metadata-only path checks. It does not open configuration,
catalog, Task, Run, invocation, artifact, submission, Task-resume or cancellation stores. The child computes the same digest
from the exact resources it opened and checks it, along with the existing root/manifest/control launch binding,
before any owner mutation, Task discovery or CLAIM_START. A mismatch refuses startup without a
generation. CLAIM_START stores the digest atomically in the immutable owner record; every owner
revision retains it. Recovery operations and clearing a Product recovery fence require the exact
retained digest. A legacy owner without a digest cannot authorize recovery.

EMPTY_OWNER_ONLY and FIXTURE_DISPATCH reject this Product-only field. When absent, request and owner
serialization omit it, preserving those modes' existing request, history and database bytes.

The fixed-resource digest change is Product-only. The Runtime control store schema and format
version stay unchanged; `EMPTY_OWNER_ONLY` and `FIXTURE_DISPATCH` request and owner-history bytes
remain unchanged. The Product queue path is exactly `product-submissions.sqlite` below the state
root. Setup provisions it explicitly with
`SQLiteProductSubmissionStore.initialize(paths.product_submissions)`. The separate Task-resume path
is exactly `product-task-resumes.sqlite` below the state root. Setup provisions it explicitly with
`SQLiteProductTaskResumeStore.initialize(paths.product_task_resumes)`. The cancellation-intent path
is exactly `product-task-cancellations.sqlite` below the state root. Setup provisions it explicitly
with `SQLiteProductTaskCancellationStore.initialize(paths.product_task_cancellations)`. Product
Runtime open, START, GET and API composition only open existing files and never initialize them.
Tracked submission delivery is wired by the Runtime owner loop. Resume and cancellation delivery
remain unwired.

The fixed-resource digest v4 intentionally does not infer or migrate a prior v3 binding. A prior
Product generation that reached verified `STOPPED` may be upgraded after the cancellation store is
explicitly provisioned: the next START pins the v4 resource set when the optional Developer
directory is absent, or v5 when present, as a new generation. Before provisioning the tenth store,
an abandoned or recovery-fenced v3 generation must be recovered or cleanly stopped using the v3
implementation and original nine-store set. Once the v4 cancellation store exists, the changed
fixed digest causes v3 abandoned recovery to fail closed. Adding or removing the Developer
directory also changes the fixed digest and requires a cleanly stopped owner before the next START.
Do not remove resources, reconstruct an old digest, or silently migrate the owner record to bypass
that refusal. A v2 owner must first complete the earlier v2-to-v3 resume-store transition while its
original eight-store set is intact; a v1 owner must first complete the earlier v1-to-v2
submission-store transition while its original seven-store set is intact.

This digest covers only fixed startup resources. Dynamic Task workspace directories, worktree Git
directories, source repositories and source repository Git directories have separate retained
identities in Product workspace records. Product checks that the source repository's current
`.git` directory or gitfile still resolves to the retained Git directory (or that a bare repository
root remains the Git directory), as well as checking the workspace `.git` target. ProductRunner
validates the binding before recovery can return READY, including when no interrupted attempt
otherwise requires inspection. This is Task-specific evidence only; it does not implement
abandoned-generation discovery, ClaimStart
recovery, automatic restart or global recovery coordination. A fixed-resource digest is not
evidence that abandoned generations were recovered.

## Project workspace isolation

The factory constructs one ProductRunner and one WorkspaceManager per Project. Each manager's
state root is fixed below `projects/<sha256(project_id)>`, which isolates worktree directories,
workspace records, Git home and locks even when two Projects reuse a Task ID. The WorkspaceManager
receives an explicit `ProjectRepositorySettings` for that same Project; it never discovers a
repository from a Task or host path.

Projects may share one repository. To prevent Git branch collisions in the shared repository,
Product worktree branch names include both Project and Task identity as fixed-width SHA-256
segments: `harness/<sha256(project_id)>/<sha256(task_id)>`. The existing unqualified
`harness/<task_id>` naming is not used by this Product factory. This namespace is an explicit
Product-only `WorkspaceManager` setting; every existing caller that omits it keeps the current
branch naming and storage layout unchanged. Workspace records pin the exact Project ID, Task ID,
repository and branch; a changed identity is refused rather than redirected. The
`workspace_ref(task_id)` provider contract stays unchanged because each resolver is already bound
to one Project-specific WorkspaceManager.

The factory sets `WorkspaceSettings.path` from a code-owned allowlist for the supported local
Linux installation. It does not read ambient `PATH`; if Git cannot be resolved from the exact
allowlist, construction fails closed. The manifest cannot change this executable search boundary.

## Process and generation behavior

The parent controller and child both select Product mode in code and verify the exact stored mode.
The parent registers immutable commands in the Product control journal. The child receives only
the explicit state root, Runtime ID, and command identity needed to reacquire control; it reloads
and validates the manifest itself after acquiring `LocalOwnerLock`.

The child constructs `ProductProjectBinding` objects only from validated manifest entries and
checks the constructed runner's exact Project and Role identities. It opens Product invocation
storage only as format version 2; version 1 is refused byte-for-byte with no migration. The
manifest never supplies provider objects or Python import paths. Version 1 constructs only the
fake adapter and fake quota observer. No ambient Codex or Claude home, credential, repository
instruction, plugin, skill, MCP catalog, or provider session is inherited or discovered.

The generation-scoped `GenerationDispatchHandoff` is constructed inside the child. Every adapter
handoff and the durable `BEGIN_STOP` transition use that same object. STOP is durably committed
under the fence before cancellation is signalled; the owner drains all Task visits and outstanding
store work before confirming STOPPED and releasing the lock. A timeout or uncertain drain records
`RECOVERY_REQUIRED` and prevents the next generation from dispatching.

## Validation and failure behavior

- Manifest parse, identity, bounds, digest, and file-identity checks complete before any store or
  provider initialization.
- A Project/Role mismatch, unavailable approved Role revision, invalid Task snapshot, or cross-
  Project Task candidate prevents runner construction or invocation.
- Existing `PRODUCT_DISPATCH` records are reopened without repair. Any other mode or control
  identity is refused without mutation.
- The resource factory does not read provider credentials or make quota calls. Default acceptance
  uses the fake adapter and offline observers only.
- Storage, manifest, catalog, Project binding, or process-boundary uncertainty is surfaced as a
  bounded sanitized diagnostic and fences further dispatch.
- The manifest and runtime mode are not a permission grant. Current Role/profile restrictions and
  Spending Guard decisions must still be checked at their existing action boundaries.

## Required acceptance evidence

Independent implementation acceptance must cover:

- strict manifest bytes, UTF-8, duplicate/unknown keys, size, ID, entry-count, and duplicate-Project
  rejection before store I/O;
- safe fixed-path derivation, symlink and metadata refusal, exact format/mode matching, and no
  implicit store creation or TaskStore migration;
- parent/child agreement on Runtime identity, Product mode, manifest bytes, and Project/Role
  bindings;
- corrupted or replaced manifest refusal before Task discovery, provider construction, or
  provider activity;
- exact Project/Role matching and pinned-snapshot refusal, including repeated Task IDs across
  Projects and two Projects sharing one Git repository;
- explicit Project-scoped workspace records and branches, plus a mid-run manifest replacement
  race proving the next provider handoff durably fences and cancels before any further send;
- unchanged default WorkspaceManager paths and branch names for callers without the Product-only
  namespace option;
- invocation-store v2 initialization and byte-preserving refusal of v1;
- exact code-owned Git search path propagation to WorkspaceManager without ambient PATH lookup;
- installed-wheel resource reconstruction from a source-external state root using fake-only ports;
- preservation of the scheduler's bounded page, recovery-first, owner-gate, cancellation-drain,
  and single-visit guarantees; and
- no Codex process, quota call, model turn, account mutation, paid action, or external write.

This protocol does not approve a Product Role or activate the Developer catalog entry. It is not
evidence for M2 live verification, account UI, release workflows, or the user review of M2.
