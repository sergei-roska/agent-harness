# Product Runtime resource and binding protocol

Status: proposed for independent review. This protocol defines the fixed local resources and
explicit Project/Role bindings needed to reconstruct an offline Product Runtime process. It does
not implement an owner/controller, persist a live provider configuration, enable Codex execution,
or complete M2.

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
ordering changes count as a new version. It checks both before each scheduler turn. A changed,
replaced, unreadable, or malformed manifest changes the owner to `RECOVERY_REQUIRED` before
further Task processing. A later generation may use a newly validated manifest only after the
previous generation has completed the accepted recovery path.

## Fixed resource layout

The resource factory derives every path from the explicit dedicated state root. Version 1 uses:

- `runtime-control.sqlite` opened in `PRODUCT_DISPATCH` mode;
- `configuration.sqlite` for Project revisions and pinned snapshots;
- `product-catalog.sqlite` for Roles, Agents, profiles, repository settings, limits and provenance;
- `tasks.sqlite` in TaskStore format v2;
- `execution.sqlite` for Product Run bundles;
- `invocations.sqlite` for provider invocation receipts;
- `artifacts.sqlite` for verified artifact bytes; and
- fixed `runner-locks`, `runner-quota-waits`, `workspaces`, and `profile-homes` directories.

The factory opens only files whose exact format identities are supported. It refuses symlinks,
unsafe ownership or permissions, foreign format IDs, incompatible mode metadata, missing required
stores, and legacy TaskStore formats. It never implicitly migrates TaskStore v1. Provisioning and
the explicit v1-to-v2 migration remain separate operations. The fixed `runtime-owner.lock` is held
for the owner's entire active generation.

One dedicated state root is one Runtime identity. The configured Runtime ID must exactly match
both the manifest and the immutable Runtime control store identity. Resource files are not
auto-created by the owner process; an incomplete root is reported as a sanitized startup failure.

## Process and generation behavior

The parent controller and child both select Product mode in code and verify the exact stored mode.
The parent registers immutable commands in the Product control journal. The child receives only
the explicit state root, Runtime ID, and command identity needed to reacquire control; it reloads
and validates the manifest itself after acquiring `LocalOwnerLock`.

The child constructs `ProductProjectBinding` objects only from validated manifest entries and
checks the constructed runner's exact Project and Role identities. The manifest never supplies
provider objects or Python import paths. Version 1 constructs only the fake adapter and fake quota
observer. No ambient Codex or Claude home, credential, repository instruction, plugin, skill, MCP
catalog, or provider session is inherited or discovered.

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
  Projects;
- installed-wheel resource reconstruction from a source-external state root using fake-only ports;
- preservation of the scheduler's bounded page, recovery-first, owner-gate, cancellation-drain,
  and single-visit guarantees; and
- no Codex process, quota call, model turn, account mutation, paid action, or external write.

This protocol does not approve a Product Role or activate the Developer catalog entry. It is not
evidence for M2 live verification, account UI, release workflows, or the user review of M2.
