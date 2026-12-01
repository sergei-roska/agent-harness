# Repository instructions

## Read before work

- Read [README.md](README.md) first for current status, the documentation map, essential constraints, and supported setup/run/check commands when available.
- Read [Agent-Harness.md](Agent-Harness.md) for product requirements, [docs/MASTER_PLAN.md](docs/MASTER_PLAN.md) for sequencing, [docs/ARCHITECTURE_DECISIONS.md](docs/ARCHITECTURE_DECISIONS.md) for decision status, and [docs/CONTRACTS.md](docs/CONTRACTS.md) for implemented configuration, execution and provider exchange schemas.
- Read [docs/UI_DESIGN_BRIEF.md](docs/UI_DESIGN_BRIEF.md) before UI work.
- The repository has a minimal installable package, locked Python toolchain, dependency compatibility tests, approved M0-02 configuration/execution and M0-03 provider exchange contracts, a standalone SQLite configuration store, and a local Control Plane bootstrap with health/API docs. M0-01 through M0-03 are complete; M0-05 has an accepted test-only recovery experiment; M0-06 has an accepted local lifecycle design; M1-01 interfaces, M1-02 configuration persistence and M1-03 offline fake boundary are complete; the standalone M1-04a SQLite per-Run execution backend is independently accepted; M1-04b provider invocation persistence is independently accepted; M1-04c offline graph reconciliation/checkpoint projection is independently accepted; M1-04d standalone artifact-byte persistence and verification is independently accepted; M1-04e deterministic fixture artifact evaluation is independently accepted; M1-04f bounded current-Task lifecycle journal and M1-04g scoped history are independently accepted; M1-04h artifact and evaluation-report publication, M1-04i terminal Run projection and M1-04j journal-verified Task closure evidence, the M1-04k closure coordinator and the M1-04l fixture Task graph are independently accepted; the M1-04 offline milestone passed independent acceptance; the M1-05 implementation sequence, M1-05a pure Runtime lifecycle contracts and M1-05b journal protocol are independently accepted; the M1-05b standalone control journal, M1-05c1 local owner-lock/process-observation primitives, M1-05c2 standalone empty-owner process and combined local EMPTY_OWNER_ONLY ownership/process gate and M1-05d1 independent local configuration/control service are independently accepted; M1-05d2 local operator commands are independently accepted; the M1-05e submission sequence and M1-05e1 pure request model are independently accepted, without submission or dispatch implementation; the M1-05e2 standalone opaque request catalog and its global index-integrity protocol are independently accepted, the e3a validated registration facade and its protocol are independently accepted, the e3b configuration preparation protocol and configuration-only context are independently accepted; the e4a immutable fixture Runtime mode protocol and standalone backend extension are independently accepted; the e4b1 pure intent protocol and journal delivery split are independently accepted; its pure model is independently accepted, without storage or dispatch; the e4b2a immutable intent retention protocol and standalone backend are independently accepted; the e4b2b observation protocol and standalone backend are independently accepted, with actual-fact integration still separately gated; the e4b3a historical control protocol and additive read API are independently accepted, without a historical head or dispatch authority; the e4b3b actual preparation/control intent-binding context is independently accepted; the e4b3c observation-audit protocol and read-only audit implementation are independently accepted, and the combined e4b3 data-integration gate is independently accepted, without owner or dispatch authority; F05 whole-fixture-run caller-cancellation draining is independently accepted, retaining the runner lock through awaited work and relay cleanup; the e4c1 fixed existing-resource binding protocol and factory are independently accepted, without owner or dispatch authority; the e4c2 fixture owner control-process protocol and its control-only implementation are independently accepted, without Task dispatch or abandoned-fixture takeover; the e4c3 integration sequence and e4c3a existing Task resource protocol and implementation are independently accepted; the e4c3b owned visit protocol and implementation and e4c3c single-generation installed owner dispatch/drain protocol and implementation are independently accepted; the fixture owner now dispatches one fake Task at a time and drains completely before STOP/recovery/lease release; e4c4 restart parking of interrupted originals, durable Task cancellation, the fixture authoring core, scenarios with the fixed action policy, the loopback fixture application API and the integrated UI are accepted; the M1 offline fake-provider milestone is accepted (independent audit and user UI review on 2026-11-03, see docs/M1_ACCEPTANCE.md). M1 is fixture-only: product Runtime, product Roles, live-provider integration and the release candidate remain open. Never present planned behavior as implemented.
- Keep repository status and reproducible setup/check commands current as each implementation slice lands.
- Current user instructions govern scope. These instructions govern contributor behavior; the specification governs product behavior. Resolve contradictions explicitly and update the affected documents together.
- Resolve answerable questions through source, project documentation, and relevant connected knowledge before asking the user. Ask for genuinely user-owned product decisions or required authorization.

## README maintenance

- Keep [README.md](README.md) useful as the primary entry point for both people and development agents.
- Update it in the same change when status, supported tooling/providers, setup/run/check commands, configuration, architecture, accepted workflow, release scope, or essential UI behavior changes.
- Keep current facts, planned behavior, accepted requirements, and unverified proposals distinct. Link to detailed source documents and keep their summaries consistent.
- Do not mark a change complete while its material README information is stale. Do not invent launch commands, dependency versions, integrations, or successful checks.

## Language and attribution

- Address the user informally in Russian. Write code, identifiers, comments, documents, artifacts, commits, PRs, and agent briefs in English.
- Use ASCII punctuation everywhere. All authored repository text must be ASCII English. Preserve an exact external quote only when necessary and clearly identified.
- Never add AI attribution, co-author trailers, generation notices, watermarks, resource attribution labels, or attribution metric environment variables.
- Keep work updates short and meaningful. Report outcomes, actual verification, remaining limitations, and the next material decision.

## Git and worktrees

- `main` is the clean release branch; preparation on `main` is complete.
- Develop each change on a dedicated topic branch in a separate Git worktree based on `develop`. This includes implementation, fixes, and routine documentation changes.
- `develop` is the main development and integration branch. Merge a reviewed and verified topic branch into `develop` according to the authorized task.
- Only the user, or an agent acting on the user's explicit instruction, promotes selected components into `main`. Never automatically merge `develop` into `main`, cherry-pick into `main`, publish a release, or push `main`.
- The complete target architecture is not the first-release scope. Do not promote optional platform features simply because they exist on `develop`.
- Before editing, inspect the current branch, worktree, status, and applicable instructions. Assign one Git owner per checkout; concurrent agents must have disjoint ownership or isolated worktrees.
- Stage named task files only. Preserve unrelated changes. Never reset, clean, force-push, rewrite history, switch another agent's branch, or remove another agent's worktree without appropriate authorization.
- Local commits and remote writes are separate actions. Do not infer permission to push from permission to initialize Git or create a local commit.

## Small, verifiable changes

- Deliver one cohesive outcome per batch with explicit boundaries, agreed interfaces, and a checkable result. Avoid bundling unrelated components into a large generated change.
- Parallelize only independent tasks with clear file/worktree ownership. Sequence overlapping work and changes that depend on unresolved contracts.
- Verify security, recovery, and shared contracts before expanding dependent functionality. Do not defer these foundations to a final hardening phase.
- Use the available delegation policy when delegating. In the owner's Codex profile, read `/home/sr/codex-work/lead-policy.md` and `/home/sr/codex-work/skills/delegate/SKILL.md` before dispatch.
- Give agents self-contained English briefs with scope, ownership, dependencies, acceptance criteria, evidence, and expected output. Reuse valid evidence; two failed attempts require reassessment.
- Use Luna and Terra for ordinary work within the owner's existing subscription. Reserve Sol for rare, specific problems. Only the owner initiates Astra directly. Never delegate to Astra. Prefer deterministic checks and short, relevant diagnostics. Preserve the verification needed for a correct result.

## Product Roles require individual collaboration

- Develop every product Role separately with the user. Never bulk-design, bulk-implement, or automatically activate a Role catalog.
- Agree the Role's purpose, boundaries, inputs, outputs, instructions, tools, permissions and skills with the user before implementation. Do not add evaluation tasks, calibration projects or pre-activation behavior trials (user decision 2026-11-03): the Harness is assembled from known components, and Role behavior is refined through the user's real use.
- Implement and review that Role as its own change. The user approves the Role definition before activation; record the accepted version.
- Role names in the architecture are examples, not approved implementations. Minimal fake-provider Role fixtures are test-only and must not be used for real user tasks.
- Codex development-session roles such as worker or critic are not product Roles and must not be copied into the product catalog.

## Architectural boundaries

- Keep the core provider-neutral. LangGraph coordinates workflow; Harness code owns business rules, scheduling, authorization, Spending Guard, and task lifecycle.
- Keep TaskStore records and graph checkpoints conceptually separate. Define and test their reconciliation before claiming restart safety. Never assume separate writes are atomic.
- Distinguish registered Role/Agent/Profile definitions from Task/Run/Step/Attempt/Action records. Agents sharing an account do not receive independent quota.
- Pin configuration and extension identities per run. Reproducibility does not preserve revoked permission; recheck live restrictions at action boundaries and resume.
- Use atomic capacity/ownership controls before concurrent execution. Developer worktrees do not by themselves solve product Runtime workspace isolation.
- Persist action intent/outcome and reconcile ambiguous side effects. Never blindly retry an external write after a crash or claim exactly-once effects without evidence.

## Runtime isolation

- Harness owns its configuration, instruction hierarchy, Role definitions, plugins, MCP catalog, skills, profile references, and task/session state.
- Do not inherit or automatically import Codex/Claude user homes, repository/home instructions, hooks, MCP, skills, plugins, history, sessions, billing fallback settings, or ambient credentials.
- Pass provider processes only explicitly allowlisted inputs from Harness-owned configuration and supported, explicitly provisioned authentication.
- Do not clone or link developer CLI homes into product profiles. An adapter that cannot suppress unapproved native configuration discovery is unsupported and must fail closed.
- Instructions used by agents to develop this repository, including this file, are not automatically Runtime instructions. Provider-internal behavior is opaque; do not claim a prompt or hook proves isolation.
- The sibling `../codex-agent-control-plane` project may be inspected as a reference for a specific uncertainty. Do not copy its code, configuration, architecture, or runtime data into this repository. Record observations and independently verify any provider assumption.

## Spending, secrets, and external actions

- No unapproved paid API use, purchased-credit spending, automatic top-up, or paid fallback. Any permitted paid action requires explicit scope and limits; unknown billing fails closed.
- A check before starting a CLI does not authorize or intercept every action inside it. Verify the actual tool/process enforcement boundary before enabling live execution.
- Keep secrets out of source, normal configuration, snapshots, logs, test fixtures, reports, and commits. Persist secret references and use the separately chosen secret-storage mechanism.
- Do not print environment dumps, token files, CLI auth stores, or credential-bearing commands. Do not request plaintext credentials in chat.
- Separate read-only quota observation from a model turn. A handshake/model probe can consume quota and needs its own authorization; never trigger one as an ordinary refresh or timer.
- Treat reset timestamps and cached quota values as observations with provenance/freshness. A reset time alone does not prove renewed availability.
- Owner decision 2026-11-30: live checks needed for M2 are authorized within ordinary account/quota and current Product limits. This includes required non-turn checks and model turns, one live Task at a time, using existing approved PRODUCT Roles and profiles for a named M2 criterion. Paid use, purchased credits, top-up, and paid fallback are prohibited. Do not force quota exhaustion; check fresh billing and availability before each provider boundary and stop on METERED/UNKNOWN, reported credits, unavailable ordinary quota, or pinned identity drift. This scope does not authorize unrelated work or bypass product isolation gates.

## Implementation and verification

- Follow the logical package boundaries in the specification. The supported Python minor and lock are `.python-version` and `uv.lock`; the host interpreter is not automatically the supported runtime. The current tested setup uses Python 3.13.12 and uv 0.11.3.
- For the current compatibility foundation, run `uv sync --locked`, `uv run --locked ruff check .`, `uv run --locked ruff format --check .`, `uv run --locked mypy src tests`, and `uv run --locked pytest -q`. Build distributions with `uv build --wheel --sdist --out-dir dist`. Update these commands when the toolchain changes; never invent successful launch commands.
- The current local development bootstrap is `./launcher.sh` (or `./launcher.sh --port PORT`); it runs a locked sync and serves the accepted local UI shell, health and API docs on loopback. It does not start Runtime or provide the complete Task UI. Keep its status and checks documented in README.
- Add dependencies only for the current slice and keep constraints and lock in sync. M0-01 compatibility fixtures do not prove product behavior.
- Begin with a fake provider and disposable local state. No live provider, model turn, external write, or real account mutation belongs in default tests.
- For behavioral changes, run the focused checks that establish acceptance. Security, durable formats, migrations, concurrency, cancellation, and recovery need relevant failure-path evidence.
- Use independent review for shared contracts and risk areas. Use a challenger only for a concrete failure hypothesis; do not add agents or repeated suites without a decision they inform.
- Documentation-only changes need structural and consistency checks, not a fabricated application test run.

## Quality and completeness

Think the problem through. Saving tokens is not a reason to stop early, skip the surrounding code, or answer a smaller question than the one asked. Sometimes think wider than the literal edit: what the user is actually trying to get, and what stays broken if only the obvious line changes.

- Read the relevant code and the decisions it depends on before changing it.
- When a narrow reading misses the point, follow the wider one and say what you widened. Do not turn that into extra features, test matrices, or process.
- A placeholder, a dodge, or a half-answer that skips the hard part is not done.
- Say the result plainly. The relaxed rules below already limit tests and ceremony. This section does not put them back.

## Autonomous Problem Solving and Definition of Done

- Treat the user's request as an objective, not necessarily
  as an exhaustive specification of the required work.
- For complex or open-ended tasks, independently establish
  a task-specific Definition of Done and verification criteria.
- Refine these criteria as new information emerges.
- Proactively investigate relevant dependencies, alternatives,
  edge cases, and architectural implications.
- Do not mistake the first viable solution for the best solution.
- Prioritize correctness, completeness, and depth over token
  efficiency, execution time, and convenience.
- Never reduce necessary investigation, implementation,
  or verification solely to conserve resources.
- Before declaring completion, critically evaluate the result
  against the objective and the established Definition of Done.
- Continue working while unresolved material gaps remain
  and meaningful progress is possible.
- Do not expand scope unnecessarily or pursue diminishing returns.
- Explicitly disclose unresolved issues, unverified assumptions,
  limitations, and incomplete work.

## UI quality

- Neumorphic design, both light/dark themes, and convenient navigation are required in the basic release. Do not substitute an unstyled temporary admin interface.
- Establish shared tokens and user-reviewable representative screens before substantial frontend implementation. Use consistent surfaces, shadows, spacing, type, focus, and interaction states across themes.
- Preserve readable contrast, visible keyboard focus, clear active/disabled states, and responsive navigation. Never rely on shadows or color alone to communicate state.
- Display unknown/stale quota and unsupported controls honestly. Do not imply exact remaining quota, a confirmed reset, or safe execution from a decorative status badge.

## Relaxed working rules (owner decision 2026-11-24)

This is the owner's personal project. It is not a client deliverable and does not go to production as a
service. Drop excess tests, review gates, process records, and production-grade severity. Where those
conflict with stricter defaults elsewhere in this file and in the planning documents, this section wins.
It does not relax thinking the problem through. These rules govern contributor behavior only, not product
behavior.

Keep (never relaxed):
- No unapproved paid API use, spending, top-up or paid fallback; no model turn or quota-consuming probe
  without explicit authorization.
- No secrets, tokens or auth stores in the repository, logs, reports or chat; no environment dumps.
- Runtime isolation of product behavior (no ambient Codex/Claude homes, credentials, hooks or MCP).
- No push, force-push, history rewrite, or any change to `main`/remotes without the owner's explicit
  instruction. Never delete or reset another agent's work.

Relaxed:
- Tests: write the minimum. Add a test only to reproduce a bug being fixed, or for a data-loss,
  spending-guard or credential boundary that cannot be checked another way. Do not add a test for every
  slice, mutation, failure path or matrix cell. Do not expand coverage as a goal. Prefer deleting a
  stale or flaky test to rewriting it, with a one-line reason.
- Verification: run only the focused checks that touch the change (affected tests, ruff, mypy on touched
  files). The full suite, installed-wheel matrix and idle-host runs are not required per change; run them
  only before the owner asks for a release or when a change is broad. Do not add a caveat that a broader
  check was skipped. A skipped broader check is not a blocker.
- Review: lead inspection of the diff is the default acceptance. Independent review is optional, used
  only when the owner asks or for a change to credential handling, the spending guard, or durable data
  formats. Review findings are advisory: fix real defects, drop pedantic ones. Existing "independent
  review required" or "pending review" gates in the plan documents are downgraded to optional, except
  those in the Keep list above.
- Process: one short status entry per change in MASTER_PLAN, not a multi-section protocol, evidence
  inventory or acceptance record. Prefer fewer, larger, coherent changes over many micro-slices. Update
  README only when status, setup/run commands or essential behavior change.
- Git: a topic branch is still used and merged to `develop` locally when the work is verified at the
  level above; a separate worktree is needed only when several agents write at once.
- Design: choose the simplest approach that works for a single local owner. Do not add protocol
  hardening, recovery matrices or fail-closed machinery for threats that do not apply to a personal,
  local, single-user tool, unless the Keep list requires it. Record the tradeoff in one line.

M5 looks suitable for a team staffed entirely by Luna. On M3 I would plan for Terra's involvement in advance. On M7 Luna can handle the measurements, and if they justify a migration I would bring Sol in for the design.

| Stage | What I would trust to Luna | Where a stronger model helps |
|---|---|---|
| M3. Second CLI and delegation | Implement the adapter after checking the provider's capabilities, shared-quota accounting, and context handoff between agents. | Terra to find out how the second CLI actually behaves on cancellation, connection loss, and restart. Sol only if it stays disputed when it is safe to hand work to another provider after a lost response. M3 plan |
| M4. Plugins and MCP | Manifests, registration, per-project tool allowlists, and the settings interface. | Sol for one end-to-end question: what happens if a running extension loses access to a secret or an action. Once the rules are fixed, Luna can do the implementation. M4 plan |
| M5. Skill selection | Nearly the whole stage. Given priorities and a budget, the expected skill set and the reason for each exclusion can be written down in advance. The result is easy to check even when the inputs are reordered. | Rare consultation when a contradiction in the rules turns up. This is the best stage for an all-Luna team. M5 plan |
| M6. Extension factories | Package validation, manifest checks, registration, and the activation interface. Luna can reuse the rules already checked in M4 and M5. | Terra to reproduce an interrupted activation or a rollback. Sol is needed if a pinned extension version conflicts with current permissions. M6 plan |
| M7. Storage and multiple workers | Measure where SQLite or a single local worker gets in the way of real work. If the limits do not show up, M7 is deferred as the plan says. | If a migration is actually needed, bring Sol in to design write-ownership transfer and rollback, and Terra to check an interrupted transfer and recovery. A mistake here can affect tasks that are already saved. M7 plan |

The documentation is good enough for Luna to lead these stages. Each card has dependencies, an observable result, and failure examples. Some cards explicitly assign defining the contract. M3, for example, still has to choose the second provider and find out what guarantees it gives. That card sets a research task well, but the adapter implementation needs that result first.

So the scheme "Luna by default, Terra and Sol for a specific question" looks reasonable for this project. In the current plan I would budget several Terra calls on M3, and more substantial Sol involvement only if a real migration happens on M7. This is an assessment of the plan's content. There has been no comparative run of the teams on these stages yet.
