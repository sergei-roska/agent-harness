# Agent Harness

A provider-neutral system for running engineering tasks across independently configured projects. One Harness is intended to support application development and projects that create skills, MCP servers, or plugins, with its own instructions, Roles, tools, policies, and execution state.

## Current status

This repository contains the preparation baseline: architecture, delivery plan, development rules, UI requirements, and reference research. Application implementation has not started. There is no dependency manifest, runnable server, test suite, accepted product Role, implemented UI, or validated provider integration yet.

The next implementation work is M0: select and pin the toolchain, define contracts, verify provider feasibility, prototype recovery with a fake provider, and review the visual direction. Preparation is not a claim that provider isolation, authentication, quota handling, or spending controls already work.

## Start here

Humans and development agents should read this README first. Agents must then read [AGENTS.md](AGENTS.md) before making changes.

| Document | Purpose |
| --- | --- |
| [AGENTS.md](AGENTS.md) | Binding contributor instructions, ownership, Git workflow, verification and safety rules |
| [Product specification](Agent-Harness.md) | Consolidated target architecture, concepts, behavior, open gates and acceptance requirements |
| [Master plan](docs/MASTER_PLAN.md) | Delivery sequence, dependencies, first-release candidate and evidence required per work item |
| [Architecture decisions](docs/ARCHITECTURE_DECISIONS.md) | Accepted constraints and proposed mechanisms that still need validation |
| [UI design brief](docs/UI_DESIGN_BRIEF.md) | Neumorphic visual direction, light/dark themes, navigation and design-review requirements |
| [Quota reference research](docs/research/QUOTA_REFERENCE.md) | Read-only observations from the earlier prototype and the limits of that evidence |

This README is the entry point and current overview. The linked documents carry detailed requirements and decision status; proposed mechanisms must not be described as implemented or accepted without evidence.

## Product foundations

- **Independent Runtime.** Harness owns its configuration, instructions, Roles, plugins, MCP catalog, skills, profile references, and task/session state. It must not automatically inherit Codex/Claude homes, native instructions, hooks, extensions, credentials, sessions, or billing fallback settings. Developer instructions used to build this repository are separate from product Runtime instructions.
- **Projects own their context.** Each Project selects its instructions, Agents, enabled capabilities, permissions, and resource policies. Global registration does not enable a capability in every Project.
- **Roles are developed individually.** Every product Role is designed, implemented, reviewed, and accepted separately in collaboration with the user. Example Role names and development-session agents are not approved product Roles.
- **Agents and accounts are distinct.** A registered Agent binds a Role to a provider/profile. Multiple Agents can share account capacity; their existence does not create additional quota.
- **Safety is part of the baseline.** Unapproved paid API use, purchased credits, top-up, and paid fallback are forbidden. Unknown billing fails closed. Explicit spending permission must have scope and enforceable limits.
- **Recovery needs evidence.** Durable task records and graph checkpoints require a reconciliation protocol. An ambiguous external action must not be blindly replayed. Pinned configuration must not preserve revoked permission.
- **Visual quality starts with the first release.** Neumorphism, light/dark themes, readable controls, visible focus, and convenient navigation are required. Representative screens and shared tokens are reviewed before substantial frontend work.

Codex CLI and Claude Code are target execution adapters, not sources of inherited product behavior. A provider capability that cannot satisfy the isolation and safety requirements is unsupported until independently verified.

## Architecture and planned stack

The Control Plane remains available while Runtime is stopped. It manages configuration, preflight, task operations, and observable results. Runtime coordinates task execution through LangGraph, provider adapters, scheduling, authorization, and durable state.

| Area | Planned choice or boundary |
| --- | --- |
| Core language | Python; supported version and dependency tooling selected and pinned in M0 |
| Workflow | LangGraph from the first version; Harness code owns business policy |
| Control Plane | FastAPI and a web interface; frontend framework remains open |
| Validation and concurrency | Pydantic and `asyncio` |
| Initial persistence | SQLite for configuration and durable records, with graph checkpoint reconciliation |
| Execution | Provider adapters with explicitly provisioned Harness-owned profiles and allowlisted inputs |
| Verification | `pytest`, fake-provider/process fixtures, relevant failure-path and UI checks |
| Later scaling | PostgreSQL or multiple workers only when justified by operational needs |

Exact schemas, versions, invocation contracts, isolation mechanisms, and provider support remain subject to the decision gates. The host interpreter or an earlier prototype is not a validated toolchain.

## First release and later work

The candidate first release is a basic one-provider Harness: one configured Project, one user-accepted product Role, a considered themed UI, task submission/results/cancellation, and proven persistence, isolation, authorization, and recovery. The user owns the exact release scope and promotion into `main`.

The full roadmap is broader: additional profiles/providers, delegation, adaptive quota allocation, project-scoped Plugin/MCP catalogs, dynamic skills, extension factories, and conditional storage/worker scaling. These features do not automatically belong in the first release. The target adaptive reserve is a best-effort 25 percent, not a claim of precisely measurable remaining quota.

Delivery proceeds through contracts/feasibility (M0), an offline fake-provider slice (M1), and the first live-provider candidate (M2), followed by individually verified later increments. See the [master plan](docs/MASTER_PLAN.md) for dependencies and acceptance evidence.

## Development and release workflow

- Current documentation and Git preparation is explicitly allowed on `main`.
- After preparation, work on a dedicated topic branch in a separate Git worktree based on `develop`.
- `develop` is the development and integration branch. Deliver small cohesive changes, verify them, review the relevant risks, then integrate into `develop`.
- Only the user or an agent acting on an explicit user request promotes selected components into `main`. Never automatically merge the full development branch into a release.
- Remote writes require authorization. Permission for the initial `main` push is not standing permission to push or release future changes.

Example for a future authorized implementation task, run from an up-to-date local checkout:

```sh
git worktree add -b feat/task-contracts ../agent-harness-worktrees/task-contracts develop
git -C ../agent-harness-worktrees/task-contracts status --short --branch
```

The example creates a development worktree; it does not start implementation or authorize any merge or push. Read [AGENTS.md](AGENTS.md) for ownership, delegation, language, secrets, and verification rules.

## Setup, running, and verification

There are no supported application installation, launch, or test commands yet. M0 must establish compatible pinned dependencies and reproducible commands before they are documented as working. Default tests will use fake providers and disposable local state; live model calls and account mutations are not default test operations.

Preparation checks cover ASCII English text, internal Markdown links, document consistency, and Git whitespace. No application test results are claimed. Current unknowns and required live-provider evidence are listed in the specification and architecture decisions.

Never commit credentials, CLI homes, Runtime databases, logs, or private account data. Store secret references in configuration. An ordinary quota refresh must not secretly start a model turn, and a reset timestamp alone does not prove renewed availability.

The earlier sibling `codex-agent-control-plane` project is reference-only. Its code, configuration, architecture, and Runtime data must not be copied into this repository.

## Keep this README current

Update this file in the same change whenever implementation status, setup/run/test commands, supported versions or providers, configuration, architecture, accepted workflow, release scope, or essential UI behavior changes. Keep the overview useful to both a human reader and a newly arriving development agent.

Link to detailed documents instead of duplicating their full content. Keep factual status, accepted requirements, proposals, and verified behavior distinct. A change is not complete when it leaves this entry point materially out of date.
