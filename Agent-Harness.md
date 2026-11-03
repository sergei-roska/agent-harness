# Agent Harness - Architecture and Implementation Specification

**Version:** 1.5

**Status:** Consolidated architecture; contracts and feasibility decisions remain open where labeled.

**Implementation language:** Python

**Orchestration:** LangGraph from the first version

**Control plane:** FastAPI with a web interface

**Initial persistence:** SQLite

This specification defines product architecture and requirements. [Master Plan](docs/MASTER_PLAN.md) carries implementation planning, [Architecture Decisions](docs/ARCHITECTURE_DECISIONS.md) carries decision status, [Quota Reference Research](docs/research/QUOTA_REFERENCE.md) records quota-source evidence, and [UI Design Brief](docs/UI_DESIGN_BRIEF.md) carries the visual design brief.

## 1. Purpose and scope

Agent Harness is one extensible system for configuring and running engineering work across projects with different technologies and goals. Example projects include Drupal applications, Godot games, JavaScript applications, and factories that develop skills, MCP servers, plugins, or other extensions. New project types must be configuration and extension concerns rather than reasons to fork the orchestration core.

The Harness provides a control plane for projects and registered capabilities, and a runtime for task execution. It accepts tasks, records runs and results, assigns registered agents to work, and coordinates providers, quota availability, approvals, and recovery. It supports project-specific instructions and allowlists for plugins, MCP servers, and skills.

This specification defines architecture and required behavior. It does not claim that any provider, CLI, profile, authentication method, quota signal, or enforcement mechanism has been verified. Such claims require the feasibility evidence in Section 15. Concrete API signatures and versioned executable contracts remain implementation decisions.

## 2. Product and architecture principles

### 2.1 One Harness, many projects

Projects share the Harness core and extension catalogs. Each project selects its own roles, agents, enabled extensions, instructions, policies, and workspace. Registering a capability does not enable it for every project. The system must keep each project's configuration, task context, authorization, and secrets isolated.

### 2.2 Control plane and runtime

The Control Plane manages project configurations and their versions, registered capabilities, compatibility preflight, task submission, run status, progress, results, cancellation, and approval/resume workflows. It must remain usable before and after Runtime is started.

One Runtime may host several project configurations. Starting or stopping Runtime is a separate operation from submitting a task. A task/run pins the applicable project configuration snapshot so its inputs are reproducible. Effective live restrictions may tighten that snapshot; a snapshot cannot preserve revoked permission.

The Control Plane is a user interface and API for configuration and operation. It is not a source-code generator. Adding role implementations, plugin code, and other programmatic extensions happens through project source code and Codex CLI, followed by validation and explicit activation. The web interface configures registered capabilities.

For local development, provide an executable `launcher.sh` that prepares the locked Python environment and starts the Control Plane bootstrap on loopback. It exposes truthful health and technical API documentation only until product workflows exist. Starting the Control Plane does not start Runtime, submit work, invoke a provider, or imply that the required product UI is implemented.

### 2.3 Runtime isolation and configuration ownership

The Harness is isolated from Codex CLI and Claude CLI configuration. Runtime owns its Roles, policies, instruction hierarchy, plugin/MCP/skill catalogs, project configuration, authentication profile references, and task/session state. It does not automatically import or inherit from developer or user CLI homes (`CODEX_HOME`, Claude homes), repository or home instructions (`AGENTS.md`, `CLAUDE.md`), native skills/plugins/MCP, hooks, history/sessions, ambient credentials or environment, or provider billing fallback settings. Codex tooling and profile instructions used to develop the Harness do not become a product Role or runtime instruction.

The adapter passes only explicitly allowlisted execution inputs from Harness-owned configuration and profile storage. Authentication is provisioned explicitly through supported provider mechanisms; adapters must not clone a CLI home wholesale. Provider-neutral core behavior and provider/CLI target adapters remain in scope. This is a binding invariant, not an open inheritance choice. Suppressing unavoidable native configuration discovery is a feasibility gate. If a CLI cannot meet the isolation requirement, its adapter fails closed and reports the capability unsupported. The Harness must not claim it has erased opaque CLI built-in semantics or verified isolation without evidence.

### 2.4 Core technology choices

- Python for the Harness.
- LangGraph for execution graph orchestration from the first version.
- FastAPI for the Control Plane service.
- `asyncio` for asynchronous work.
- Pydantic for typed data and validation.
- SQLite initially for configuration and durable execution records.
- `pytest` for automated verification.
- PostgreSQL and multiple workers are a migration path only when required; they are not launch requirements.

LangGraph coordinates execution and checkpointing. It does not replace the durable TaskStore, authorization policy, provider adapters, quota scheduler, or Spending Guard.

## 3. Core concepts and records

The data model distinguishes stable registered definitions from per-execution records. The list below describes required conceptual records and does not promise all fields or implementations exist today.

### 3.1 Stable registry definitions

- **Role:** Source-defined purpose and base instructions. Developer, Reviewer, Tester, Architect, Researcher, Skill Engineer, and MCP Server Engineer are illustrative examples only; none is an approved ready-to-activate product Role.
- **Agent:** A registered execution configuration that associates a role with a provider and account profile plus execution settings, capabilities, priority, concurrency limits, and permissions. An Agent is not an always-running process, provider, account, or independent quota.
- **Provider:** A registered adapter family for an execution provider or CLI. The adapter hides provider-specific invocation and result handling behind versioned contracts.
- **Account Profile:** A provider authentication/configuration reference. Secrets are not ordinary project configuration values. Quota is tracked against the real shared quota identity where known, not multiplied per Agent.
- **Plugin:** A Harness integration package that offers defined capabilities and lifecycle behavior. Plugin implementations are added through code and activated after validation.
- **MCP Server:** A protocol endpoint exposing tools, resources, or other protocol capabilities.
- **Skill:** A portable package of instructions, resources, and optionally scripts for a class of work.
- **Project:** A workspace and isolated configuration selecting roles, agents, extension allowlists, instructions, execution policy, and security policy.

Agents may share roles and account profiles. Delegation assigns registered Agents to task steps. Dynamic recursive subagent creation is an optional future capability, not the foundational hierarchy. Multiple Agents sharing a profile compete for shared capacity and quota.

### 3.1.1 Product Role development lifecycle

Develop each product Role separately in collaboration with the user. For one Role at a time, discuss and agree its purpose, boundaries, instructions, required inputs, and expected outputs. Then implement that scoped definition and have the user approve it before activation. Activation is not gated on evaluation tasks, calibration projects or behavior trials; Role behavior is refined through the user's real use once the Harness executes, resumes and switches accounts. Do not bulk-implement a Role catalog or autonomously design or activate new product Roles. Codex session worker and critic delegation roles are internal development workflow roles, not product Roles in the Harness. Minimal Role fixtures used to test the fake-provider slice are test fixtures only and are not approved production Roles.

### 3.2 Per-execution records

- **Task:** A user's requested outcome, associated with one Project and its pinned configuration snapshot.
- **Run:** One execution attempt or continuation of a Task, with lifecycle status and selected capabilities.
- **Step / Attempt:** A graph unit of work and its bounded execution attempts, agent assignment, inputs, outputs, and failure details.
- **Action:** A potentially external operation with authorization decision, intent, outcome, and reconciliation information.
- **Artifact:** A result or file reference produced or consumed during execution.
- **Approval:** A decision record bound to an action and the relevant execution context.
- **Configuration Snapshot:** A versioned record of effective project configuration and extension identities used for a run.

### 3.3 Definitions and versions

Definitions are registered and versioned separately from project selection and task execution. A running task records the versions or immutable identities of definitions it used. Updating an extension must not silently mutate a running task's pinned artifacts. Exact schema, hashing, packaging, and compatibility contracts are open decisions in Section 15.

## 4. Execution architecture

### 4.1 Main components

- **Control Plane:** Project/configuration management, preflight, Runtime lifecycle control, task operations, and reviewable status.
- **Harness Core:** Business rules, security policy, configuration resolution, durable task lifecycle, and coordination contracts.
- **LangGraph Orchestrator:** Graph nodes and transitions for validation, planning, authorization, agent selection, execution, result evaluation, checkpointing, waiting, recovery, and completion/failure.
- **Agent Registry and Selector:** Resolves registered Agents suitable for a step, considering role, capabilities, project permission, provider compatibility, profile state, priority, and scheduling policy.
- **Provider Adapter:** Invokes an eligible provider/CLI, collects structured outcomes where supported, and handles timeout, cancellation, process exit, and diagnostics.
- **Quota Scheduler:** Tracks profile/shared-bucket availability and selects, defers, or resumes eligible work under the configured allocation policy.
- **Spending Guard:** Independently enforces the prohibition on unapproved spending and gates applicable side effects.
- **Extension registries:** Discover and validate plugins, MCP servers, and skills, then provide only project-authorized capabilities to Runtime.
- **TaskStore:** Durable business and execution records, distinct from LangGraph checkpoint storage.

The graph may contain plan/evaluate loops and delegated steps, but all retries, concurrency, and recursive behavior must be bounded by explicit contracts. No implementation may treat a prompt instruction or an agent's claim as proof that an action was authorized or a task completed.

### 4.2 Task lifecycle

The durable task state model includes:

`PENDING`, `RUNNING`, `WAITING_FOR_QUOTA`, `WAITING_FOR_APPROVAL`, `RECOVERING`, `COMPLETED`, `FAILED`, and `CANCELLED`.

Resource-capacity queueing does not require a new state. It may remain `PENDING` with a recorded wait reason, subject to the eventual contract. State transitions, commit order between TaskStore and graph checkpoint, scheduler ownership, and reconciliation are unresolved decisions.

Retries are bounded. Cancellation must propagate to descendant work and the relevant process tree. Recovery must inspect durable action outcomes before repeating external effects. Exactly-once external effects are not guaranteed; where the provider cannot support idempotency or reconciliation, ambiguous outcomes must not be blindly replayed.

### 4.3 Run behavior

For a task, the runtime validates its project snapshot and compatibility, creates a Run, resolves instructions and authorized capabilities, plans or selects steps, obtains agent assignments, authorizes applicable actions, executes, persists outputs and checkpoints, evaluates task-specific completion criteria, and then completes, fails, waits, or recovers. Tasks may be submitted while Runtime is available; Runtime startup itself does not submit a task.

When provider capacity is unavailable, the scheduler records the evidence and wait reason. Resume occurs only after the configured availability process says the work can safely proceed. Polling, wake-up, and fairness rules remain decision items. A provider error is not automatically classified as quota exhaustion.

## 5. Instruction and context assembly

The effective agent context has these named layers:

1. Fixed machine-enforced safety and authorization policy.
2. Global Harness instructions.
3. Base instructions for the selected Role.
4. Project instructions.
5. Project-specific instructions for the selected Role.
6. Optional Agent-specific instructions.
7. Task goal and task-specific constraints.

Fixed policy is enforced by program behavior and cannot be overridden by prompt text. Prompt assembly alone is not an enforcement boundary. The Control Plane must provide an effective-context preview and compatibility preflight before execution.

The precedence of conflicts among ordinary Harness instruction layers remains unresolved. Concatenation order must not be represented as proof of precedence or enforcement. Native provider/CLI repository and home instructions are excluded by the isolation invariant in Section 2.3; the feasibility of suppressing their discovery must be verified for each adapter. The runtime must report unsupported or conflicting Harness configuration rather than claim controls are active when they are not.

The web interface provides textareas for project-wide instructions and each selected project-role pair, and an optional Agent-specific field. Base Role instructions remain source-defined. The preview should identify assembled layers and applicable restrictions without exposing secrets.

## 6. Projects and Control Plane behavior

The Control Plane manages project identity, workspace location, project type/tags, enabled Roles and Agents, project instructions, role-specific instructions, optional agent-specific instructions, plugin/MCP/skill allowlists, execution policy, and security policy. Project types remain extensible and must not require a fixed core enumeration.

Required user workflows include:

- Configure registered capabilities and save versioned project configuration.
- Preview effective configuration and run compatibility preflight.
- Start and stop Runtime separately from task submission.
- Submit a task to a selected project.
- Inspect task/run state, progress, outcomes, artifacts, errors, and wait reasons.
- Cancel a task and its descendant work.
- Review an approval request and resume after a valid decision.

The Control Plane includes the following functional areas. Navigation and visual layout remain flexible within the required visual direction below.

| Area | Required capabilities |
| --- | --- |
| Dashboard | Show Projects, Runtime status, active and waiting Tasks, and warnings. |
| Projects / Instructions | Create and configure Projects; edit project instructions and per-Project Role instructions. |
| Roles & Agents | Inspect existing Role definitions; create, edit, and disable Agent configurations that use existing definitions; edit optional Agent-specific instructions. Role implementations are added through source code. |
| Plugins | Browse registered Plugins, their status, requirements, and Project enablement. |
| MCP Servers | Inspect registered servers, connection health, exposed tools/resources, and Project permissions. |
| Skills Matrix | View Skill availability, compatibility, and policy by Project and Role or Agent. |
| Accounts & Providers | Inspect supported authentication status, provider health, and known quota/billing observations. |
| Execution Policy | Configure allocation strategy, target reserve, and concurrency limits. |
| Security & Spending | Review spending policy, scoped approvals, and authorization decisions. |
| Tasks & Runs | Submit and inspect Tasks, progress, assignments, artifacts, approvals, cancellation, and recovery. |
| Configuration History | Compare configuration versions and roll back to a prior version without mutating running Tasks or overriding live revocation. |

These capabilities do not decide chat UX, endpoint paths, remote deployment, or role-based access control.

### 6.1 Visual design and frontend requirements

Visual quality is a product requirement. The interface uses a coherent neumorphic design with raised and inset surfaces, convenient navigation across the required Control Plane areas, and both light and dark themes. Text and controls must have readable contrast, visible focus and state, and clear distinctions between active and disabled controls. The first basic release must be visually considered; an unstyled temporary admin interface is not an acceptable release UI.

Before substantial frontend implementation in Milestone 1, establish design tokens and navigation, and prepare representative light and dark screens for user review. The required visual direction, themes, and navigation are product requirements; the frontend implementation framework remains open. The prior prototype is not a source for the Harness UI layout.

## 7. Extensions and project-scoped capability

### 7.1 Plugin

A Plugin is a Harness integration package, not a synonym for MCP. Its manifest includes `plugin_id`, `name`, `version`, `description`, `capabilities`, `required_permissions`, `required_secrets`, `project_compatibility`, `dependencies`, `configuration_schema`, `health_check`, and `test_status`. Its implementation must participate in discovery, validation, activation, health reporting, capability invocation, and deactivation or rollback as applicable.

This list defines information and lifecycle responsibilities, not concrete Python signatures or a complete executable schema. Plugin code is not activated merely because it was generated or placed in a directory.

### 7.2 MCP Server

An MCP Server is a protocol endpoint. Its definition records identity/version, launch or connection method, transport, configuration, authentication reference, permissions, project compatibility, health check, and discovered tools/resources. The Harness discovers or validates exposed capabilities and applies project/server/tool allowlists before capabilities reach an Agent. A required server that fails preflight blocks the affected Project configuration. An optional server may be skipped with a warning; failed preflight never grants or broadens permissions. A Plugin may internally use or expose MCP; the architecture does not require duplicate implementations for the same integration.

### 7.3 Skill

A Skill is instructions, resources, and optionally scripts. It is distinct from both a Plugin and an MCP Server. Its metadata includes `skill_id`, `name`, `description`, `version`, `capabilities`, `compatible_roles`, `compatible_project_types`, `dependencies`, `estimated_context_cost`, `required_permissions`, and `test_status`. Scripts are executable side effects and must be subject to the same enforcement boundary as other execution mechanisms.

### 7.4 Catalogs, activation, and project allowlists

The global catalogs may contain many Roles and extensions, but each Project has its own allowlist and configuration. No global auto-enable is permitted. Disabled Plugins, MCP Servers, tools, or Skills must not be exposed to that Project's agents. Registration and activation require validation; activation and rollback behavior must be versioned and reviewable.

Potential integrations such as Confluence, Slack, Salesforce, Google Tag Manager, and Figma are examples, not launch commitments. A Drupal project, Godot project, JavaScript project, or extension factory can each choose a different capability set.

## 8. Skill selection and context budgets

The system needs a dynamic skill matrix showing project, Role or Agent, candidate Skill, compatibility, and whether it is available, allowed, required, forbidden, or applicable to a task. A Skill enabled for a Project is not automatically sent to every Agent.

Selection must consider project and task relevance, Role and provider compatibility, mandatory/forbidden settings, dependencies and conflicts, overlapping functionality, permissions, and context cost/budget. The project or role policy may bound count and context usage; there is no universal magic skill count. Invalid requirements and context overflow must be rejected or explained.

The selection algorithm, ranking evidence, tie handling, conflict resolution, progressive loading, and budget overflow behavior remain open. Any selection process must account for cost and context use and make its inputs and outcomes observable. No hidden paid model call is acceptable. Cross-provider handoff must have a portable context contract and redaction rules; provider-internal sessions are not presumed portable.

## 9. Providers, profiles, quota, and allocation

### 9.1 Initial profile targets

Initial feasibility targets are Codex Work, Codex Home, and Claude Work. Claude Home and other profiles are examples for future configurations, not additional launch requirements. An Agent selects a provider and Account Profile only through supported mechanisms verified for that provider. Authentication is provisioned explicitly through supported mechanisms and Harness-owned profile references; wholesale CLI-home cloning or ambient credential inheritance is not permitted. Profile identity does not imply an independent quota bucket.

No provider capabilities, authentication formats, CLI flags, quota APIs, billing rules, or account policies are asserted as facts by this specification. Unsupported capabilities must be reported, not simulated as working.

### 9.2 Allocation policies

Adaptive allocation is the default target. Sequential profile use and role-based allocation remain selectable alternatives. The target reserve is 25 percent. It is best effort and must include source and freshness of the observation; it is never a guaranteed measured remainder. Shared quota buckets matter even where logical profiles differ.

Quota state and billing state are separate. Quota may be unknown while billing is known, and billing may be unknown while quota is known. Unknown quota does not authorize a paid path. Read-only quota snapshot/refresh operations are distinct from model turns. Reset timestamps are hints, not proof that quota has reset. A model probe is optional and requires separate explicit authorization and cost classification; it must never be triggered implicitly as a quota refresh or to reset a window. Resume requires fresh availability evidence. The conservative scheduling behavior for unknown or stale observations remains a decision in Section 15.

The scheduler considers task requirements, Role/Agent suitability, known availability, shared bucket identity, target reserve, task priority, concurrency, and authorization. It may switch or wait only using supported signals and applicable policy. Atomic slot accounting, fairness, polling/backoff, and bounded retry rules require explicit contracts.

### 9.3 Spending Guard

Spending Guard is mandatory before the first real provider or side-effect-capable integration is enabled. It cannot be deferred until multiple live CLIs or plugins exist.

By default, paid API use, purchased-credit use, and automatic top-up are forbidden. A user may explicitly opt in to a paid API fallback with scoped approval and limits where the provider supports enforcement. Unapproved automatic paid fallback is forbidden. A profile switch does not authorize top-up; top-up requires a separate policy and explicit authorization. Unknown billing fails closed for the affected action. Unknown action outcome blocks blind replay. Safe configuration, inspection, and other independently authorized work may continue.

A pre-launch check cannot intercept actions performed inside a CLI process. The enforcement boundary for CLI tools, subprocesses, plugins, scripts, MCP, and native configuration discovery must be decided and evidenced before relying on Spending Guard for those actions.

## 10. Security, permissions, and approvals

Authorization is evaluated at the action boundary for applicable operations. Enabling an extension or starting a provider does not authorize every operation it can perform. Persisted configuration stores secret references, not plaintext secrets; a dedicated secret mechanism is required. Secrets must be isolated by project/integration and excluded from ordinary configuration displays and logs. External writes must not bypass per-action authorization. Runtime must not obtain credentials, billing fallback, or provider configuration implicitly from ambient environment or native CLI homes.

An approval must bind to the actor, Task/Project, action and arguments, effective configuration, scope, and relevant expiry/revocation state. Resume must recheck current restrictions. A pinned configuration is a record of execution inputs, not a durable grant of permission. The approval contract and which safe operations require approval remain open decisions.

The architecture does not select a sandbox, tool gateway, credential isolation design, or deployment security model in advance. These must be chosen based on the actual enforcement boundary and verified before live side effects are enabled. The dedicated secret storage and reference mechanism is a gate in the selected security design.

## 11. Persistence, checkpointing, and recovery

SQLite initially stores configuration versions and durable execution records. LangGraph checkpointing stores graph progress. TaskStore and checkpointing are separate responsibilities and their source-of-truth relationship, transaction order, and recovery reconciliation protocol must be specified.

Before an external action, the system should persist a durable intent/action identity where possible. It then records the result and reconciliation evidence. Idempotency keys should be used where supported. If the process crashes after a side effect but before checkpointing, recovery must reconcile the action before retrying. A provider that offers no idempotency or reconciliation cannot support a promise of exactly-once effects.

Scheduler ownership must survive concurrent local submissions and restart. Atomic claims/leases or an equivalent mechanism, plus orphaned CLI process discovery and cleanup, are required design outcomes even for a single Runtime. The concrete mechanism remains open.

## 12. Observability and outcomes

Runs should retain sufficient structured records to explain configuration snapshot, assigned Role/Agent/provider/profile, enabled extension identities, state transitions, approval decisions, quota observations, action intent/outcome, errors, artifacts, and recovery decisions. Logs must avoid secrets and should not imply a stronger guarantee than the evidence supports.

Agent output alone does not prove task acceptance. Completion criteria are task-specific and must identify validated results or artifacts. The system reports unsupported capabilities, unknown outcomes, stale evidence, and preflight failures clearly.

## 13. Logical source layout

The following is a compact logical layout, not a binding package contract:

```text
agent-harness/
  pyproject.toml
  README.md
  src/agent_harness/
    app.py
    control_plane/       # FastAPI configuration and runtime/task operations
    core/                 # Harness rules, graph, task lifecycle, recovery
    projects/             # Project configuration and snapshot resolution
    roles/                # Source-defined role catalog
    agents/               # Agent registry and selection
    providers/            # Provider adapters and feasibility capabilities
    accounts/             # Profile references and quota observations
    scheduler/            # Allocation and concurrency
    policies/             # Spending Guard, authorization, execution limits
    plugins/              # Plugin catalog and lifecycle
    mcp/                   # MCP registry, client lifecycle, permissions
    skills/                # Skill catalog, matrix, selector
    state/                 # TaskStore, records, LangGraph checkpoint integration
    observability/         # Structured logs and audit records
  extensions/
    roles/
    plugins/
    mcp_servers/
    skills/
  tests/
```

## 14. Implementation sequence

Safety, minimal logging, durable records, and recovery are cross-cutting prerequisites. Do not defer them to a final hardening phase. Feasibility experiments and safe scaffolding can proceed in parallel where they do not depend on unresolved live-provider decisions.

### Development policy

Deliver work in small, cohesive batches with one clear goal, agreed interfaces, and separate verification. Develop each product Role separately with user collaboration under Section 3.1.1. Deliver infrastructure in small, verifiable slices. Independent tasks may proceed in parallel when ownership is disjoint. Verify security, recovery, and shared contracts before expanding dependent features.

### Development and release workflow

Documentation and Git scaffolding preparation may occur on the current `main` branch. Future implementation work uses separate topic branches and Git worktrees based on `develop`, then merges into `develop`, the primary development and integration branch. Keep `main` as a clean release branch. Only the user or an explicit user instruction promotes chosen components to `main`; no automatic merges or pushes to `main` are permitted.

The complete platform in this specification is the target architecture, not an obligation for the first release. A safe one-provider baseline at Milestone 2 is a candidate for Release 1, not a settled release scope. The exact first-release feature selection and promotion of components to `main` are user-owned decisions. The first release should be a basic working Harness with a visually considered UI and must retain its required safety and recovery behavior.

### Milestone 0: Feasibility and initial contracts

Run bounded provider/CLI feasibility experiments using only explicitly scoped, supported read-only or authentication access. Separate read-only quota snapshot checks from optional model-turn probes. Any model turn requires separate explicit authorization and cost classification; it must not be an implicit refresh or a means of automatically triggering a quota reset window. Treat reset timestamps as hints, and require fresh availability evidence before resuming work. Record evidence and unsupported capabilities. Safe scaffolding is fake-provider-only and does not invoke live providers or external side effects.

The user-supplied prior prototype at `/home/sr/Projects/Workspace/codex-agent-control-plane` is reference-only. Do not copy its code or architecture, or inherit its artifacts into the Harness.

### Milestone 1: Fake-provider vertical slice

Establish design tokens and navigation, and prepare representative light and dark screens for user review before substantial frontend implementation. Then implement Project, minimal non-production Role fixtures, Agent, configuration persistence/versioning, project and role textareas, optional Agent-specific instructions, effective-context preview, compatibility preflight, task/run records, and a LangGraph execution path with SQLite checkpointing. Demonstrate restart recovery, project isolation, and denial of unsafe simulated actions using a fake provider. Product Role implementation and activation remain gated by the per-Role lifecycle above.

### Milestone 2: One real CLI

Before the first real user task, complete the individual user-collaborative development and acceptance of the first product Role under Section 3.1.1; no illustrative or unapproved example Role may be substituted. Then enable one real CLI only after its auth, billing, and enforcement gates are evidenced. Support real task submission and results, timeout, cancellation, approval flow where applicable, logs, and recovery evidence. Include automatic resume of interrupted and quota-waiting work and automatic switching between that CLI's configured account profiles, both driven by verified signals and never enabling paid use. These are core requirements, not later increments; the user confirmed on 2026-11-03 that earlier plans wrongly deferred them to Milestone 3. Do not rely on a pre-launch Spending Guard to control unmediated actions inside the CLI.

### Milestone 3: Second CLI and registered-agent delegation

Add the second CLI when supported by the feasibility matrix, additional supported profiles, assignments of registered Agents to steps, and shared-profile concurrency controls. Extend quota switching and wait/resume across providers, and add bounded concurrency, only for signals and controls that have been verified.

### Milestone 4: Project-scoped integrations

Implement the Plugin and MCP lifecycle, project-scoped allowlists, capability discovery/preflight, and disabled-tool enforcement. Validated activation and pinned extension identities are required from this milestone's outset. Require the same side-effect and billing gates as for providers.

### Milestone 5: Skills

Implement the dynamic skill matrix, selection policy, compatibility checks, required/forbidden rules, context budgets, conflict/dependency behavior, and explainable rejection/selection outcomes.

### Milestone 6: Extension factories and lifecycle

Extend factory workflows through normal Project configuration and activation. Add immutable/versioned artifacts, rollback, and broader reliability on top of the validation and pinned identities established in Milestone 4.

### Milestone 7: Storage and worker migration when needed

Move to PostgreSQL or distributed/multiple workers only when scale or operational needs require it. Preserve task/configuration semantics and add concurrency/recovery evidence for the new deployment model.

## 15. Decision register and risk gates

Each entry names the missing decision, the milestone it blocks, the evidence required, and the default posture while unresolved. These gates do not prevent fake-provider development when that work can remain safe and deterministic.

1. **Deployment and Runtime lifecycle.** Missing: local single-user versus remote/shared deployment, supported operating systems, supervision, and start/stop lifecycle; remote access and authentication needs are open. Blocks: deployment implementation and remote exposure, not Milestone 1. Evidence: deployment/lifecycle decision record and tested start/stop/restart behavior on selected OS. Default: local development assumptions only; do not expose remote access.
2. **Provider feasibility.** Missing: per-provider/version support for non-interactive structured output, separate auth/config, model selection, tool/MCP/skill/instruction controls, cancellation, quota/error signals, billing mode/fallback control, and suppression of native configuration discovery. Blocks: each corresponding live-provider capability, including use of a CLI that cannot meet the isolation invariant. Evidence: reproducible feasibility matrix with versions, commands/configuration, observed behavior, poisoned-native-config isolation results, limitations, and sources. Default: report unsupported or unknown; fail closed on an adapter that may inherit native configuration; no simulated support or paid path.
3. **Enforcement boundary.** Missing: control over CLI built-in tools, shell subprocesses, plugin code, skill scripts, MCP operations, and environment/credential isolation; choose verified sandbox/tool gateway/environment/credential isolation. The no-inheritance rule is binding; whether a CLI can suppress native config discovery is a feasibility question, not a product choice. Blocks: live side effects and claims of enforced Spending Guard. Evidence: threat/boundary decision plus probes demonstrating denied actions cannot bypass per-action authorization and poisoned native configuration cannot alter effective instructions, tools, credentials, or billing behavior. Default: deny affected external writes and unknown-billing/effect actions; continue safe configuration work.
4. **Approval contract.** Missing: actor, Task/Project/action/arguments/config binding, scope, expiry, revocation, and resume recheck; also whether safe operations require approval. Blocks: implementation of approval-gated real actions. Evidence: approval contract and cases proving argument/config changes and revocation invalidate approval. Default: no approval means no gated action; recheck current restrictions on resume.
5. **External action reconciliation.** Missing: durable action IDs, intent/result records, supported idempotency keys, reconciliation, and unknown-outcome handling. Blocks: retryable external effects. Evidence: crash-gap scenarios for each supported action and provider reconciliation behavior. Default: do not blindly replay an ambiguous side effect; no exactly-once claim without provider support.
6. **TaskStore/checkpointer and scheduler recovery.** Missing: source of truth, commit order, reconciliation protocol, atomic claims/leases or equivalent ownership, and orphaned CLI process handling. Blocks: restart recovery and concurrent task execution. Evidence: transaction/recovery design plus crash and local concurrent-claim demonstrations. Default: single Runtime, bounded execution, reject/serialize work if ownership is uncertain.
7. **Runtime workspace ownership.** Missing: concurrent task workspace ownership and review/integration process; product Runtime worktree versus serialization/isolation remains open. This decision concerns task workspaces, not the mandatory developer branch/worktree workflow in Section 14. Blocks: concurrent changes to a shared Runtime workspace. Evidence: ownership/integration workflow and isolation demonstration. Default: serialize writes or isolate Runtime workspaces; permission separation alone is not filesystem isolation.
8. **Quota observation and scheduling.** Missing: state/provenance/freshness, read-only snapshot/refresh semantics, polling/backoff/wake rules, unknown fallback, shared quota identity, atomic slot accounting, fairness, bounded retries, and loop budgets. Blocks: automated quota switching and concurrent scheduling. Evidence: provider-specific observation matrix, separating read-only quota snapshots from optional authorized/cost-classified model probes; reset timestamps treated as hints; fresh-evidence resume cases; scheduler contract; stale/unknown/concurrency scenarios. Default: conservative wait or reject when capacity is unknown; do not infer remaining quota, treat a reset timestamp as proof, trigger implicit model turns, or authorize billing.
9. **Versioned extension contracts.** Missing: adapter/plugin/MCP/skill/config schemas, capability/error/event contracts, artifact versions/hashes, activation and rollback. Blocks: third-party/programmatic extension activation. Evidence: versioned schemas and compatibility/lifecycle examples, including rollback without changing pinned runs. Default: only validated built-in/fake implementations; reject incompatible or unverifiable artifacts.
10. **Context, skills, and completion contracts.** Missing: ordinary Harness instruction precedence, evidence that native config discovery is suppressed, skill ranking/conflict/budget behavior, portable handoff contents/redaction, and task-specific acceptance validation. Blocks: deterministic live context assembly, skill auto-selection, and task completion claims. Evidence: runtime validation cases with deterministic outcomes for conflict, native-config isolation, overflow, redaction, cost/context accounting, and artifact-based acceptance. Default: show unresolved Harness conflicts, fail closed if native configuration may be discovered, reject invalid/overflowing requirements, expose selection steps and cost/context use, make no hidden paid call, and do not mark success based only on Agent output.

## 16. Acceptance requirements

These are required observable outcomes for implementation; they are not tests already run.

| Milestone | Acceptance outcome |
| --- | --- |
| 0-1 | Fake-provider task completes with a validated result; configuration and extension identities are pinned; restart restores a coherent task/run; project settings and secrets do not cross project boundaries. |
| 1 | Unsafe simulated actions are denied; effective instructions and compatibility issues are visible before execution. |
| 2 | A supported real task completes with a validated result; provider death or verified quota exhaustion records evidence and enters a safe wait/recovery path; cancellation terminates the CLI process tree; poisoned native CLI homes/repository configuration cannot change Harness instructions, tools, credentials, billing, skills, plugins, MCP, hooks, or history/session state; an adapter that cannot demonstrate isolation fails closed; no unapproved spending occurs; interrupted or quota-waiting work resumes automatically without blind replay, and observed quota exhaustion switches eligible work to another configured profile of the same CLI. |
| 2-3 | A crash between external side effect and checkpoint triggers reconciliation; ambiguous outcomes are not blindly retried; revoked permission is blocked on resume. |
| 3 | Shared-profile concurrency is enforced across Agents; cancellation reaches delegated work; quota switching and wait/resume across providers follow verified signals and bounded scheduling policy. |
| 4 | A disabled plugin, MCP server, or tool cannot be called by that Project; action authorization applies to external writes. |
| 5 | Invalid skill requirements, conflicts, and context overflow are rejected or explained; selected skills and exclusions have recorded reasons. |
| 6 | Extension factory workflows use validated activation and pinned identities; rollback is available; configuration rollback or extension updates do not mutate artifacts pinned by a running task or override live revocation. |

Completion requires both the applicable milestone evidence and task-specific result validation. Requirements do not imply a provider capability exists before it is verified.
