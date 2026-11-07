# Post-M2 Delivery Plan

Status: planning only. Every slice below is PLANNED / NOT STARTED. This document
organizes work after M2; it does not accept contracts or authorize implementation,
provider/model/account activity, spending, or promotion to `main`.

## Operating rules

- M3 starts only after explicit M2 exit: all M2 gates, restart and quota-wait
  behavior, same-provider profile switching, real-provider isolation and spending
  evidence, UI review, and user review of the minimal release candidate are accepted.
  An adapter implementation alone does not satisfy this gate.
- M2 remains in progress. Its open integration and restart gates are recorded in
  [MASTER_PLAN section 7](MASTER_PLAN.md#7-m2---one-real-provider-and-the-basic-release-candidate).
- Before each slice, its execution brief must name exact files, a dedicated
  worktree, the baseline commit, owner, dependencies, acceptance evidence, and
  reviewer. The lead assigns active owners; this plan does not allocate unknown
  agents.
- Contracts and feasibility evidence precede dependent implementation. Keep each
  slice small, independently review shared/security/recovery contracts, and
  parallelize only disjoint work after interfaces are accepted.
- M3 slices run in dependency order: feasibility, adapter implementation, shared
  capacity, delegation/handoff, then integrated switching and recovery. M4 follows
  M3, M5 follows M4, and M6 follows M4/M5. M7 read-only measurement may run as
  independent discovery; migration design/implementation must wait for its evidence
  and user-approved scope. Only independent discovery or disjoint contract work may
  overlap; changing this milestone order is a user decision.
- Paths under `src/agent_harness/` are existing context or candidate boundaries.
  New modules and contracts are proposals until individually reviewed and accepted.
- Preserve Harness-owned runtime configuration and explicit allowlists. Never
  inherit native homes, instructions, hooks, MCP, skills, sessions, credentials,
  environment, or billing fallback. Pin config and extension identities per run,
  recheck live restrictions at actions and resume, journal action intent/outcome,
  reconcile ambiguity, and never blindly retry an unknown effect.
- Unknown or stale quota remains unknown/stale; reset times are hints. Read-only
  quota refresh must not start a model turn. Paid fallback and top-up remain denied
  unless separately authorized with explicit scope and limits.
- Product Roles are agreed with the user one at a time. No bulk Role catalog,
  automatic activation, evaluation task, calibration project, or pre-activation
  behavior trial. Developer-session roles are not product Roles.
- A developer worktree is not product Runtime workspace isolation. Runtime writes
  require their own ownership or isolation evidence.
- Each milestone's user-owned decisions are explicit below. The plan does not
  settle first-release scope, Role definitions, live provider authorization,
  spending approval, or `main` promotion.

## M3 - Second CLI and registered-Agent delegation

Entry: explicit M2 exit and a user-selected second-provider target, with scoped
feasibility work authorized as needed. Verify the provider/version capabilities
before planning support; do not assume it supports Codex-equivalent sessions,
quota signals, isolation, or cancellation.

| Slice | Scope and boundary | Observable deliverable and required failure evidence |
| --- | --- | --- |
| M3-01 Feasibility and isolated adapter contract | First. Extend the evidence and provider contract boundary around `providers/base.py`, `providers/codex/`, and `contracts/providers.py`; candidate second adapter under `providers/<provider>/`. | Versioned capability matrix and reviewed adapter contract. Show poisoned native-home/repository config, ambient credential, and unsupported-capability cases fail closed. Live probes require separate scope and authorization. |
| M3-02 Second adapter implementation | Depends on accepted M3-01 contract and exact provider/version selection. Candidate `providers/<provider>/` and shared `providers/base.py` boundary. | Implement a fake-backed adapter with normalized request/result/events and explicit Harness-owned auth/profile, quota observation, cancellation, and recovery behavior. Prove unsupported native features stay unsupported; add exact-version evidence. Separate authorized live acceptance is required before claiming live support, and may not trigger model turns or external writes without their own authorization. |
| M3-03 Shared quota identity and capacity | Depends on M3-01 and M3-02. Proposed `accounts/` and `scheduler/` packages; existing provider observations remain in `providers/`. | Deterministic shared-bucket identity, atomic profile/bucket capacity claims, and bounded scheduling policy. Exercise two profiles sharing a bucket, concurrent claims, stale/unknown observations, lease loss, and cancellation during reservation. |
| M3-04 Registered-Agent assignment and portable handoff | Depends on M3-01 contracts and M3-03 capacity. Candidate `agents/`, `core/`, and `contracts/` boundaries; current `roles/` remains source-defined. | Assign only registered Agents to bounded steps and hand off an explicit redacted portable context, never provider session files or native configuration. Exercise incompatible Agent, missing context, secret redaction, changed permission, and bounded delegation rejection. |
| M3-05 Cross-provider wait, cancellation, and recovery | Depends on M3-03/04. Candidate `scheduler/`, `state/`, `core/`, and provider adapter boundaries. | Verified signals drive bounded switching/wait/resume; cancellation drains descendants and provider processes. Exercise stale reset hint, unknown billing, provider death, partial/unknown effect, owner restart, revoked permission, and no-blind-replay recovery. |

Exit gate: both provider boundaries meet independently verified isolation and
capability evidence, including implemented second-adapter behavior plus any separately
authorized live acceptance; shared-bucket accounting is atomic; assignment and
portable handoff are bounded and redacted; cancellation/recovery and fresh-evidence
switching pass focused failure-path review. No unsupported capability is approximated.

User-owned decisions: second-provider target and any live-check scope; acceptable
cross-provider handoff contents; any product Role needed for an actual task (defined
separately with the user). Provider auth or model turns are never implied by this plan.

## M4 - Project-scoped Plugin and MCP integrations

Entry: M3 exit, preserving the planned M3 -> M4 order, plus the accepted M2/M3
provider action-authorization, approval, enforcement-boundary, and secret-storage
foundations needed to define extension contracts. Reprioritizing M4 ahead of M3 is a
user decision. These provider foundations do not authorize Plugin/MCP secrets or
actions. M4-01/02 establish and review extension-specific contracts; dependent
implementation starts only after those contracts are accepted. Proposed mechanisms in
[Architecture Decisions P04/P07](ARCHITECTURE_DECISIONS.md#2-proposed-implementation-mechanisms)
must not be treated as accepted implementation.

| Slice | Scope and boundary | Observable deliverable and required failure evidence |
| --- | --- | --- |
| M4-01 Manifest and identity contracts | First contract slice. Candidate `contracts/`, proposed `plugins/` and `mcp/`; current configuration/snapshot models are in `contracts/configuration.py`. | Define and review versioned Plugin/MCP manifests for identity, capabilities, compatibility, dependencies, permissions, secret references, configuration, health, and test status. Specify malformed/unknown versions, identity/hash mismatch, and incompatible dependency behavior. |
| M4-02 Extension secret and action boundary | Depends on M4-01 and the accepted M2/M3 foundations. Candidate `contracts/` and proposed `policies/`, `secrets/`, `plugins/`, and `mcp/`. | Define and independently review extension-specific secret-reference scope, action authorization, approvals, revocation, and live rechecks. Follow the accepted contract with a separate scoped implementation brief for scoped secret resolution, per-action mediation, revocation checks, and secret redaction, including actual refusal-path tests. Provider-only secret or action contracts do not substitute for these contracts or enforcement. |
| M4-03 Registration, preflight, and project allowlists | Depends on accepted M4-01 contracts and accepted M4-02 enforcement. Candidate `plugins/`, `mcp/`, project snapshot/configuration boundaries, and `control_plane/`. | Implement registration and discovery against the accepted manifests and implemented action/secret boundary; required connection failure blocks the affected configuration, optional failure is visible, and disabled server/tool/plugin cannot be reached. Exercise malformed manifests, health timeout, unauthorized capability, and project cross-contamination. |
| M4-04 Pinned activation, rollback, and UI slice | Depends on M4-03 and accepted user-reviewable UI tokens. Extend `control_plane/web/` and the local API only through explicitly reviewed contracts. | Explicit project activation pins immutable identities; rollback creates a reviewed config revision without changing existing run pins or overriding live revocation. Add a minimal settings/preflight view in both themes with unknown/error/disabled states and keyboard/focus evidence. |

Exit gate: manifests and identities are versioned; permission and dedicated-secret
boundaries are evidenced; project/tool allowlists block disabled capabilities;
required/optional preflight outcomes are truthful; activation/rollback preserve run
pins and current restrictions; representative UI passes the existing design brief.

User-owned decisions: integration types and project scope to enable; approval
presentation and any interaction that changes authorization; exact UI grouping and
review of representative screens. External writes remain separately authorized.

## M5 - Skill matrix and deterministic selection

Entry: M4's manifest, allowlist, permission, and pinned-identity contracts are
accepted. Skill selection must use only registered and project-authorized Skills.

| Slice | Scope and boundary | Observable deliverable and required failure evidence |
| --- | --- | --- |
| M5-01 Skill metadata contract | First. Candidate `contracts/` and proposed `skills/`; do not change Plugin/MCP identity semantics. | Versioned metadata for compatibility, capabilities, dependencies, conflicts, permissions, context-cost estimate, and test status. Reject duplicate IDs, invalid versions, unresolved references, and unbounded values. |
| M5-02 Matrix and deterministic policy | Depends on M5-01. Proposed `skills/` plus project configuration and preflight boundaries. | Matrix exposes candidate state for Project and Role/Agent: compatible, required, forbidden, allowed, unavailable, or inapplicable. Selection is deterministic with explicit required/forbidden precedence and tie rules. Exercise conflicts, cycles, missing dependency, provider incompatibility, and nondeterministic input order. |
| M5-03 Budgeted selection and explanation | Depends on M5-02 and accepted context accounting. Proposed `skills/` and context assembly boundary in `core/`. | Enforce configured count/context budgets and return reasons for each inclusion/exclusion plus accounted estimated cost. Exercise exact budget boundary, overflow, impossible requirements, overlapping capabilities, and cost-estimate absence; reject or explain without hidden model calls. |
| M5-04 Context preview and selection UI | Depends on M5-03 and the accepted token/component system in `control_plane/web/`. | Project/Role/Agent matrix and effective context preview show selected Skills, exclusions, permissions, cost, stale/unavailable items, and overflow in both themes. Exercise narrow view, empty/loading/error states, keyboard use, and project-scope changes. |

Exit gate: selection is deterministic from pinned inputs, compatibility and policy
are checked, conflicts/dependencies/budgets fail visibly, reasons and estimated
context cost are recorded, and the matrix cannot expose a disabled or unauthorized
Skill. An estimate is not a provider token measurement.

User-owned decisions: project-specific required/forbidden Skills and budgets;
whether a proposed Skill belongs in a project. No catalog-wide enablement is implied.

## M6 - Extension factories and lifecycle

Entry: M4 activation/rollback and M5 deterministic selection have passed their exit
gates. Factory work uses ordinary Projects, authorization, allowlists, and validation.

| Slice | Scope and boundary | Observable deliverable and required failure evidence |
| --- | --- | --- |
| M6-01 Factory Project contracts | First. Candidate project configuration and `contracts/`; no new universal project-type enumeration. | Define factory inputs/outputs as project-scoped configuration and immutable artifact references. Validate malformed request, invalid source identity, disallowed capability, and cross-project reference. |
| M6-02 Artifact validation and provenance | Depends on M6-01 and M4 identity contracts. Candidate `state/`, artifact, and extension package boundaries. | Validate generated source/package against declared manifest, digest, compatibility, dependency and required checks before registration. Exercise byte mutation, missing evidence, incompatible manifest, and validation timeout. Generated code is data until explicit activation. |
| M6-03 Explicit activation and rollback | Depends on M6-02 and M4-04. Candidate `plugins/`, `mcp/`, `skills/`, configuration history, and Control Plane boundaries. | User-reviewed activation creates a new project configuration revision; rollback selects a prior immutable artifact in a new revision. Exercise failed activation, interrupted rollback, current revocation, and a running Task retaining its original pin. |
| M6-04 Factory UI and lifecycle recovery | Depends on M6-03. Extend `control_plane/web/` with the reviewed design system. | Show validation evidence, diff/identity, requested permissions, affected Project, activation decision, and rollback status. Exercise restart between artifact validation and activation, stale config, denied permission, and incomplete artifact recovery. |

Exit gate: factory output is validated and immutable before registration; activation
is explicit and project-scoped; rollback is a new auditable revision; running work
retains pinned identities; and live restrictions still apply after rollback.

User-owned decisions: each factory Project's purpose and permissions; approval of
each product Role individually before activation; whether a particular extension is
activated. No automatic Role or extension catalog activation.

## M7 - Storage and worker migration only when measured limits require it

Entry: read-only measurement and discovery may be planned and gathered to determine
whether SQLite or one local worker limits a specific accepted need; no separate
approval is required before those measurements. Migration design, implementation, or
cutover requires measured evidence and user-approved scope. Until a need is shown,
retain SQLite and the bounded local owner model.

| Slice | Scope and boundary | Observable deliverable and required failure evidence |
| --- | --- | --- |
| M7-01 Measure and decide | First. Gather bounded metrics at existing `state/`, `runtime/`, and scheduler boundaries; no production data export. | Document workload, contention, latency, failure, and operational limits with a go/no-go decision. Exercise representative concurrent claims and recovery locally; do not infer distributed need from a benchmark alone. |
| M7-02 Conditional target design | Only after M7-01 go decision. Proposed storage adapter and worker-ownership interfaces, preserving current logical ports such as `state/interfaces.py`. | Compare a specific PostgreSQL and/or multi-worker design against requirements: transaction boundaries, ownership, deployment, backup, migration, operations, and failure model. No automatic PostgreSQL or distributed rewrite. |
| M7-03 Migration and rollback protocol | Depends on accepted M7-02 design and selected deployment decision. New files/interfaces named in an exact implementation brief. | Versioned migration with snapshot/backup, consistency validation, cutover/rollback, idempotency, and explicit ownership transfer. Exercise interruption before/during/after cutover, stale owner, duplicate writer, partial data, and restore. |
| M7-04 Bounded implementation and acceptance | Depends on migration review and authorized scope. Keep application semantics and provider boundaries unchanged unless separately reviewed. | Implement only the measured requirement; compare records and invariants across old/new stores and demonstrate exclusive owner behavior, cancellation, crash recovery, and rollback without losing action evidence or run pins. |

Exit gate: a measured need justifies the change; migration and rollback are reviewed;
task/configuration semantics, action journal and reconciliation, ownership, crash
recovery, and operational evidence hold across the new boundary. Otherwise M7 stays
deferred with SQLite and the local worker.

User-owned decisions: scope of migration implementation after evidence, operational
deployment target and cost/maintenance tradeoffs, and any production cutover. This
plan authorizes none of those actions.

## Reference documents

- Product scope and acceptance requirements: [Agent-Harness.md sections 7-16](../Agent-Harness.md).
- Current milestone order and verification strategy: [MASTER_PLAN sections 7-9](MASTER_PLAN.md#7-m2---one-real-provider-and-the-basic-release-candidate).
- Proposed mechanisms and decision status: [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md).
- Implemented schema limits: [CONTRACTS.md](CONTRACTS.md); UI requirements: [UI_DESIGN_BRIEF.md](UI_DESIGN_BRIEF.md).
