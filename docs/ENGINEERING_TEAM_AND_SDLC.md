# Engineering team and SDLC catalog

**Design guidance, 2026-11-25.** The owner chooses who supervises a Run. Choose Luna when a wrong
result is cheap to detect, Terra when the next decision depends on observing the system, and Sol
when an unresolved contract affects several dependent tasks. Any of the three
can lead the same workflow. Worker assignments can span GPT and Claude accounts.

These are proposed ways of staffing engineering work. The Harness currently has no three-mode
selector. The product Role approval process and the M2 Developer and Reviewer/Tester definitions
have their own scope. See [Applying this design](#12-applying-this-design).

## 1. Who owns what

The owner sets the outcome, supervisor mode, permitted accounts and spending limits. The supervisor
holds the original request, its constraints and the evidence needed to accept it. It chooses the
workflow, delegates bounded decisions, integrates one result and accounts for unresolved work.
A worker can challenge a brief with a counterexample. The supervisor resolves technical questions
and takes a change of product intent back to the owner. After a handoff or interruption, check the
result against the original request as well as the latest subtask.

| Choice | What it determines |
| --- | --- |
| Supervisor mode | Which GPT model holds the lead responsibility across the Run. Only the owner changes this choice. |
| Engineering role | The decision a participant owns, its allowed actions, and the artifact it owes the next participant. |
| Model and reasoning effort | Who is a good fit for that decision and how much reasoning it merits. Workers may use a different model, provider or effort from their lead. |
| Account Profile | The explicitly provisioned provider account through which an eligible Agent can work. Several Profiles can draw on one quota bucket. |
| SDLC and domain pack | The stages, tools and checks appropriate to the change and project. These apply in every supervisor mode. |

## 2. Choosing a supervisor and workers

### 2.1 The three owner-selected modes

| Supervisor | Choose it when | Work the supervisor owns | Delegate only what changes the outcome |
| --- | --- | --- | --- |
| **Luna** | The goal and boundaries are known. A source comparison, reproduction or deterministic check can settle acceptance. Examples include a point fix, a codemod or implementing an agreed API. | Keep the work queue small. Identify the source requirement, name the check and inspect the integrated diff. Handle a trivial local edit directly when the existing check suffices. | Give Luna or Haiku a bounded slice. Use Terra or Sonnet for an observation the checks cannot supply. If two requirements conflict, send the sources and one counterexample to an authorized Sol or Opus specialist. Luna retains the lead. |
| **Terra** | The system exists, but the result of each experiment determines the next edit. Examples include an intermittent integration fault or a keyboard interaction that fails only in the rendered UI. | Reproduce the symptom at the actual entry point. Choose the next experiment, interpret the result and own integration. For visual acceptance, exercise the specified states and viewports. | Give source tracing and bounded fixes to Luna or Haiku. Terra can own a coupled integration slice. Use Sol or Opus for a specific unresolved invariant. If Terra authors the change, another participant performs any required independent check. |
| **Sol** | The method or contract is open, evidence conflicts, or a mistaken premise would invalidate dependent work. Examples include recovery across an ambiguous external effect and a new cross-component protocol. | Trace competing constraints to their sources, look for a counterexample, decide the technical semantics and produce an acceptance case. Return a product tradeoff to the owner. | Give evidence collection and implementable slices to Luna or Haiku, and an empirical integration question to Terra or Sonnet. Once the contract is fixed, Sol reviews the integrated evidence. Keep Sol turns focused on decisions that affect multiple slices. |

Start with one lead and the smallest team that can supply the missing evidence. A familiar subject
and a check the owner can describe often make Luna sufficient even for a large change.

For a change to journal recovery, Luna can lead when the expected states and a failing fixture
are already known. Choose Terra when the contract is settled but only a restart experiment can
locate the fault. Choose Sol when the team still has to decide what a retry means after an
unconfirmed write. A specialist hands its decision, assumptions and acceptance case back to
the selected lead.

**Mode selection and handoff.** Carry the owner's selected supervisor and eligible worker choices
in the Run's pinned configuration in the proposed design. A worker reaching a limit cannot elect
a new supervisor. If the selected model is unavailable, preserve completed work and report the
missing capacity. Resume under applicable live restrictions, or let the owner select a different
mode for the next Run. For a phase handoff, pass the accepted revision, open decisions, original
constraints, checks already run and remaining authorized budget.

### 2.2 What the local evidence supports

| Model | Observations and limits | Routing implication |
| --- | --- | --- |
| Luna (`gpt-6-luna`) | On the 12 reasoning tasks shared by high and xhigh, both solved 10 with different errors. The coding study found missed requirements and review errors. The owner separately reports four Lunas coordinating on a real task for two days without observed goal drift. | Use low for mechanical checks, medium for source tracing and high for ordinary implementation or multi-step coordination. A difficult bounded task with an independent check can still suit Luna. Check requirements that a passing local test could miss. |
| Terra (`gpt-6.1-terra`) | Low, medium and high each solved 12 of 16 tool-free reasoning tasks and missed the same constrained-counting family. The local team profile favors empirical integration and visual inspection. The benchmark did not measure supervisory or visual acceptance quality. | Start with medium for a bounded reproduction and consider high for ownership of an integration loop. When reasoning stalls, use an instrumented run, a calculation or a targeted investigation. Base visual findings on the rendered artifact and interaction. |
| Sol (local profile `gpt-6.2-sol`) | The **tested** GPT-6.1 Sol solved 0/4, 3/4 and 4/4 on the hard counting family at low, medium and high. In the coding study Sol high identified the conflict between editing a journal in place and preserving its immutable anchors. Review exercises also produced missed defects and false findings. | Medium suits a focused consultation. Consider high for conflicting invariants and xhigh for a difficult comparison with a concrete decision at stake. Carry the hypothesis forward to 6.2 and verify the answer on the actual case. |
| Haiku, Sonnet, Opus | The owner's Claude team uses Haiku for bounded execution and research, Sonnet for empirical integration and interaction checks, and Opus for difficult methods and contracts. Its local model-observations sheet had no per-model entries at the time of this review. | These are starting assignments based on team practice. Choose among eligible accounts using the question, available tools and cost of verifying the answer. The GPT scores do not establish Claude performance or equivalent effort settings. |

The reasoning study used one isolated tool-free attempt per completed task and configuration. The
coding study covered 11 local task families. Neither compared the three complete supervisor modes.
The local MLflow archive adds a small field observation. Of 55 task-version rows in
`blackboard_task_export`, three distinct Luna tasks (two implementation, one research) had recorded
acceptance, with effort missing. Three Terra rows carried high effort and no acceptance value. Cost
was missing on all 55. A missing verdict is unknown. The active `codex_turns` and `claude_code`
experiments contained traces with no recorded valid trace assessments at inspection. These records
cannot rank supervisors by quality or cost per accepted task.

Source notes from 2026-11-25 follow.

- `~/codex-home/{luna,terra,sol}.md` summarizes the underlying studies in
  `~/Documents/reasoning-benchmark/analysis/`, particularly `model-profiles-and-effort.md`,
  `behavioral-profiles-roles.md` and `codex-subagent-system-design.md`.
- `~/codex-home/agents/*.toml` and `skills/terra-supervision/SKILL.md` under that home describe
  current assignments, local delegation and reporting. `luna_research` and `luna` use the same
  model with different assignments.
- `~/.claude/skills/team-lead/SKILL.md` and its `references/model-observations.md` distinguish
  the Claude team's routing practice from measured results.
- For the MLflow snapshot, group the archived experiment's task-version tags by observed model,
  effort, task type and acceptance, and count distinct task IDs before interpreting outcomes.
  Use aggregate metadata. Runtime has no dependency on these homes or on the MLflow archive.

### 2.3 Staffing a mixed-account Run

1. Identify the next decision and its cheapest credible check. Use a deterministic tool directly
   when it can supply the answer. Reserve model time for work that benefits from judgment.
2. Filter to eligible Agents by the role and its required tools, supported model/effort
   settings and authorized accounts. Check current restrictions, billing eligibility and shared
   quota buckets. If the billing basis is unknown, stop before dispatch. Resolve each assignment
   to a concrete Agent, its versioned Role, provider and Account Profile. A second Agent on the
   same account cannot create capacity.
3. Compare eligible candidates by the total work through acceptance, including supervisor context,
   worker reasoning, checks, selection, retries and integration. Subscription quota and estimated
   token cost are distinct from a provider charge. If costs are unknown, use the smallest
   checkable assignment that fits the owner's limits and record the uncertainty.
4. A specialist request names the unanswered question, the evidence already available, the allowed
   budget and what goes back to the implementer. Local delegation, including Terra assigning a
   source check to Luna, consumes the parent's budget. Use one writer per scope. An owner may
   authorize a Luna-only team or allow a single specialist consult for the same Luna-led Run.

For example, in Terra mode a Claude Haiku implementer can fix a pinned focus-order defect, while
Terra verifies keyboard navigation in the browser. In Luna mode, Sol can resolve one conflict
about retry semantics and hand back a crash case for Luna to implement. In Sol mode, a Terra
investigation can show which effects survive a restart before Sol chooses the recovery contract.
Each example assumes the named workers are authorized and the adapter supports the needed tools.

A mode choice alone grants no provider turn, paid fallback or quota probe. If the only suitable
worker or required independent check falls outside the authorized scope, report the unmet need
and continue independent work. Keep credentials, provider homes, native hooks, history and MCP
configuration outside handoffs. The product must use explicit Harness-owned configuration and
separately provisioned authentication. See the [product specification](../Agent-Harness.md).

## 3. Engineering roles

### 3.1 Responsibilities and model fit

Use a separate participant when the work requires independent authorship, verification or a
different permission. A role describes a responsibility and can be performed by the chosen lead
within its scope. For independent review, a separate participant inspects the original requirements and exact revision.

| Role | Inputs and ownership | Deliverable and authority | Candidate model fit |
| --- | --- | --- | --- |
| `lead` | Owner request, project constraints, budget and mode. Own the original goal across handoffs. | Plan, scoped briefs, integration decision and final evidence. Merge accepted work locally as authorized. Leave protected actions and product choices with the owner. | Exactly the selected Luna, Terra or Sol. |
| `explorer` | One factual question and its source or environment. Read within scope and use disposable probes. | Sourced finding, scope searched and remaining uncertainty. A counterexample can settle the question. | Luna research or Haiku for source tracing. Terra or Sonnet when each experiment changes the next one. |
| `architect` | One costly technical decision, alternatives tried and constraints. Read sources and experiment in scratch. | Decision, assumptions, rejected alternative and an acceptance case someone else can run. Surface conflicting product requirements. | Sol or Opus for an unresolved contract. Terra or Sonnet can settle a bounded integration decision by observation. |
| `designer` | Owner intent, usage context, references and constraints. Own the spec and scratch prototypes. | Criteria, relevant states, budgets and explicit choices left to the owner. | Luna or Haiku for a known template, Terra or Sonnet for interactions, Sol or Opus for consequential technical framing. |
| `check-author` | Contract, criteria and existing tests. Own a check that distinguishes the intended behavior. | Reproduction, fixture, executable check or observation protocol. Freeze independent checks before seeing candidates. | Luna or Haiku for deterministic checks. Terra or Sonnet for a test rig or empirical measurement. Consult on ambiguous semantics first. |
| `implementer` | Approved brief, owned paths and verification method. Own the change through a usable result. | Scoped patch or artifact, executed checks and open issues. No edits to independent gates or outward-facing effects. | Luna or Haiku for bounded delivery, including UI code. Terra or Sonnet for coupled implementation and observation. See section 3.3 for specialist writing. |
| `verifier` | Original criteria, actual candidate revision and relevant failure mechanism. Read and run checks independently of the writer. | Observed pass, reproducible defect or missing evidence. Use the actual entry point. Return fixes to the writer. Final integration belongs to the lead. | Luna or Haiku can run pinned checks. Terra or Sonnet can inspect rendered or runtime behavior. Sol or Opus can challenge a specific consequential invariant. |
| `operator` | Runbook, target, abort conditions and explicit action authority. | Before/after evidence, health and rollback status. Observation and changing live state require different authority. | Luna or Haiku for a scripted operation, Terra or Sonnet for an incident or rehearsal. An account or model has no implicit action rights. |

### 3.2 Specializations

| Specialization | Composition |
| --- | --- |
| Game designer | `designer` + games |
| Level designer | `implementer` + games/level (output includes a reachability or navmesh check) |
| 3D/2D/audio artist | `implementer` + asset-pipeline (budget validation, in-engine import proof) |
| Art director | `verifier` review mode + art bible |
| Playtester | `verifier` + games (scripted playthrough, observations per criterion) |
| UX/visual reviewer | `verifier` + web or games UI (screenshots per viewport and state) |
| Accessibility auditor | `verifier` automated scan + `verifier` keyboard and screen-reader flows |
| Security reviewer | `verifier` review mode + security (check the control and its failure case) |
| Performance analyst | `explorer` profiling + `verifier` statistical mode |
| Prompt engineer | `implementer` + agent-systems |
| Eval engineer | `check-author` + agent-systems (eval set, graders, held-out split) |
| MCP/plugin/skill integrator | `implementer` + mcp (conformance run) |
| SEO | `verifier` + web |
| Docs writer | `implementer` + docs (commands in docs are executed by the check) |
| Data/ML engineer | `implementer` + data-ml (metric report against frozen baseline) |
| Migration engineer | `implementer` + migration risk review |
| SRE / incident responder | `operator` observe mode + `explorer` + infra |

### 3.3 When a specialist should write

A narrow Sol or Opus write assignment can pay off when explaining the method would effectively
write the patch, one writer must resolve interacting invariants, and a missed defect could cause
material harm such as lost data or unintended spending. Agree an independent way to
check the result first. Otherwise the specialist returns the resolved contract and a check to the
implementer. Choosing Sol as supervisor still leaves ordinary implementation with the most economical suitable worker.

## 4. Domain packs

A pack supplies project conventions, approved skills and tools, gate commands and the invariants a
reviewer should challenge. Attach the relevant sections to the role and select checks that address
the actual change. These are examples for the project types covered by the design.

| Pack | Typical roles | Acceptance gates (deterministic first) |
| --- | --- | --- |
| games | designer, implementer (code, levels, assets), check-author, verifier (playtest, perf, art) | Headless build/export; no new errors in the run log; seeded progression and save-compatibility cases; p95 frame time and memory within budget on the reference scene and target profile; asset budgets and import validation; scripted playthrough reaches each criterion; input and accessibility criteria |
| web | designer, implementer, check-author, verifier (UX, a11y, SEO, security) | Unit/API tests; browser e2e journeys; visual regression within threshold at named viewports and states (empty, error, focus); automated a11y scan with zero serious/critical; keyboard flows; LCP/CLS/INP budget on a throttled profile; no console errors; security headers and dependency audit; status, redirect and canonical behavior |
| cms (Drupal, WordPress) | explorer, implementer, verifier, operator | Clean config export/import with no unexpected diff; update hooks on a copy; role-access matrix (anonymous and roles); cache variation and invalidation; coding-standard lint; deprecation/upgrade scan; inherited config (Views displays, field storage vs instance) diffed against siblings |
| harness / orchestrator | architect, implementer, check-author, independent verifier for protected boundaries | State-transition tests; crash/restart reconciliation and idempotency; duplicate and stale results; revoked approval; writer isolation (no ambient homes, credentials, hooks, MCP); spending-guard tests; durable-format round trip; cancellation; quota and retry exhaustion |
| agent-systems (multi-agent, subagents, prompts) | architect, implementer (prompt engineer), check-author (eval engineer), verifier statistical | Handoff schema validation; lost/duplicate/stale message cases; turn, loop, delegation and budget caps enforced by tests; eval pass rate at target with an interval over N repeats; held-out floors; cost and turns per task within budget; sampled trace review |
| mcp (servers, plugins, skills) | explorer, implementer, check-author, verifier | Discovery and conformance round trip (initialize, list, call); input/output schema validation; malformed input, denied permission, timeout and cancellation cases; secret redaction; path/permission boundaries; manifest validation; install, update and removal in an isolated host; skill trigger eval (should and should not trigger) |
| data-ml (data, ML, LLM features) | explorer, implementer, check-author, verifier | Versioned dataset and split; schema and leakage checks; metric vs frozen baseline with interval and slice floors; reproducible seed; cost and latency per call within budget; fallback behavior |
| infra | architect, implementer, operator, verifier (R2) | Plan/dry run with no unexpected destroy or replace; policy lint; secret scan; idempotent re-apply; drift check; rehearsal and tested rollback on staging; health probes and post-change observation |
| cli-lib (default) | implementer, check-author, verifier | Public API/command diff reviewed; exit codes and streams; compatibility with existing callers; install from the built artifact; doc examples executed; full platform matrix on release only |

## 5. SDLC catalog

Select one primary workflow per item. The steps describe work and its dependencies. Assignments
follow sections 2 and 3. The lead can cover several steps in one context where independence allows.
At acceptance the lead compares the integrated revision with the request and records the evidence.

| ID | SDLC | Trigger (measurable) | Stages | Check: who, when | Parallel / Best-of-N | Cap |
| --- | --- | --- | --- | --- | --- | --- |
| S1 | Point fix | One module, interfaces unchanged, reversible, expected diff <= 50 lines, defect reproduces or behavior directly checkable | implementer writes repro, shows fail on base, fixes, runs pinned gates -> lead-accept (a trivial R0 edit already in context is done by the lead) | Implementer writes it first (fail-on-base log in report); under R1/R2 check-author writes it before dispatch | None, N=1 | 3 |
| S2 | Contracted feature | 1-3 components; lead can write signatures, data shapes, error cases now; criteria measurable | designer if criteria missing -> lead writes contract -> check-author tests + 1-2 hidden cases, fail on base, frozen -> implementer per disjoint slice -> lead merges or assigns one integration writer -> verifier -> lead-accept | check-author before implementation | Up to 3 disjoint slice lanes; Best-of-2 on one slice only if eligible (section 6.3) | 6 |
| S3 | Mechanical sweep | >= 10 sites, one rule stateable as a pattern, exceptions <= 10 percent | explorer inventory with counts and exceptions -> implementer one exemplar, lead approves -> codemod (preferred) or disjoint shards per directory -> verifier | Lead writes completeness query before fan-out (old count 0, new count = inventory) + applicable project checks | Shards; no Best-of-N; exceptions become S1 items | 3 codemod, 2 per shard |
| S4 | Integration change | Contracts across >= 2 components must change and cannot be pinned without design, or shared state with ordering/lifecycle/recovery | explorer per component -> architect resolves the open contract -> owner only if product or irreversible -> lead freezes contract and order -> check-author contract and e2e/fault tests, fail on base -> implementer owns integration; frozen pieces become S2 children -> verifier -> R1/R2 review | check-author before integration | Children only; one integration writer; no Best-of-N on the whole | 6 (children keep own caps) |
| S5 | Spike | No one-sentence method with a code reference, unknown cause, or no discriminating check can be written yet | Lead names 2-4 distinct hypotheses, the measurement and a turn box -> one probe first (explorer or implementer in throwaway worktree; use an empirical investigator when findings determine the next probe), a second distinct probe only if it can change the decision -> lead selects by measurement; architect only for a judgment tradeoff | Measurement defined before probes | Max 2 probes per round, 1 round; spike code never merged | 2 |
| S6 | Refactor (behavior-preserving) | No behavior change intended, more than one file, not a uniform rule | explorer maps callers -> check-author characterization/differential tests passing on base, mutation proof -> implementer with one owner if module boundaries move -> verifier | Before edits | Disjoint components only | 6 |
| S7 | Migration / upgrade | Dependency, framework, runtime or platform version change; schema or data format change; CMS major upgrade | explorer break list from changelogs/deprecation scans -> architect for data migrations or framework majors -> check-author migration test on representative fixture/data copy + interrupted rerun + rollback check -> deprecations as S3 child, rest as S2 children, data script by implementer -> verifier dry run forward and back on a copy -> operator cutover only with authorization (S16) | Before rehearsal | Independent inventory lanes; one migration writer; no Best-of-N | per child; data script 4 |
| S8 | Performance | Numeric target or measured regression (frame time, p95 latency, LCP, memory, build time, cost) | check-author harness + budget assertion -> verifier baseline distribution (N runs, variance) -> explorer profiles and ranks hotspots -> implementer owns a known fix or an empirical tuning loop per hotspot -> verifier statistical comparison + correctness suite | Workload, environment, sample count, target pinned before edits | Best-of-N up to 3 per hotspot (frozen numeric check ranks candidates) | 6; stop at target or after 2 hotspot rounds with < 5 percent gain |
| S9 | Security fix | Known defect or failed control. Always R2 | explorer identifies the affected boundary -> check-author covers expected denials and legitimate use on disposable data -> implementer remediates -> independent verifier checks the control and regressions | Before remediation | One writer | 4 |
| S10 | Incident / hotfix | Live system broken now: outage, data at risk, failed deploy, SLO breach | operator observes, explorer traces recent changes -> lead pins health probes, abort and rollback signals -> rollback preferred if runbook and authorization exist, else compressed S1 by implementer -> verifier confirms recovery -> operator deploys under pre-authorized incident runbook or owner authorization | Repro in a 30-minute box, else symptom smoke check; lasting regression check added after stabilization | Parallel evidence collection only; one action owner | 3, then rollback or owner |
| S11 | UI / visual | Acceptance is mainly rendered appearance or interaction | designer lists references, states, viewports -> check-author interaction tests, visual baselines, a11y scan -> implementer with visual tools if edits need a live browser or engine -> verifier interactive pass (viewports, states incl. empty/error/focus, keyboard) -> lead views screenshots | Before implementation | Best-of-2 only when a frozen visual baseline exists (taste is not a check) | 6 |
| S12 | Content / assets | Deliverable is assets or content: models, textures, sprites, audio, animation, levels, CMS content, copy, localization | designer asset spec and rubric with one example -> check-author schema, budget, naming, import, license checks -> implementer per asset or batch (scripted or interactive depending on the target), verified sample first -> verifier in-engine or in-target check -> verifier review mode for art direction per batch | Before production | Per asset/batch after a verified sample; Best-of-N up to 3 only for free local generation | 3 per asset |
| S13 | Agent / prompt / eval iteration | Change to agent behavior (prompts, tool schemas, routing, skills, LLM feature quality) judged by an eval | explorer localizes failures from traces -> check-author eval cases and graders with held-out split -> verifier baseline -> implementer changes prompt/tools -> verifier statistical N repeats with interval -> verifier reads sample of failing traces | Before the change; held-out split hidden from implementer; eval author is not the prompt author | Best-of-N up to 3 prompt variants (frozen eval ranks them) | 5 rounds; stop at target or 2 rounds without significant gain |
| S14 | Research report | Deliverable is a sourced answer, comparison or recommendation; no system change | Lead states the questions and what evidence settles them -> explorer per independent source family (max 3) -> lead synthesizes, spot-checks decisive claims -> architect only on conflicting evidence or a judgment call | Claim coverage and source quality defined before collection | Parallel by source | 1 round + 1 follow-up |
| S15 | Audit | Assess an existing system against a standard: security, a11y, performance, quality, licenses, upgrade readiness | Lead pins scope, controls, severity criteria -> verifier runs scanners -> verifier review mode per dimension (match the verifier to the failure mechanism and apply R2 for critical controls) -> lead verifies every high-severity finding | Controls pinned before inspection | Disjoint surfaces; auditors independent of the audited work; no fixes inside the audit (findings become S1/S2/S9 items) | 1 pass per dimension |
| S16 | Release | Package, publish, tag, deploy or cut over existing work | implementer changelog and version bump -> verifier release gates on the exact release candidate (full suite, clean build, install from built artifact) -> operator rehearsal, rollback plan exists -> lead checks authorization -> operator executes the authorized runbook -> verifier smoke and health over the observation window | Target identity, smoke/health gates, abort triggers pinned before rehearsal | One action owner | Up to 2 authorized attempts. Reconcile unknown effects before retry, then follow the rollback conditions |
| S17 | Greenfield / MVP (composition) | New product or repo, or >= 5 features with no usable baseline | designer minimum journey and product spec; one batched owner request for open product choices -> S14 or S5 for stack choice -> architect architecture and skeleton contract -> implementer walking skeleton end to end with CI gates (S4-like) -> waves of S2 (+ S11, S12) -> light S15 -> S16 if delivery needs release | check-author pins milestone acceptance and clean-start journey before the first slice | One working vertical slice first, then parallel at stable boundaries | Parent 5 direct + children's own caps |

Caps are planning ceilings. The initial item token ceiling is three times the estimate, bounded
by the owner's remaining authorization. Stop at the first applicable limit. Count fresh
implementer dispatches, including competing candidates, against the item and its remaining budget. Where the table caps probes, rounds or action attempts,
use that unit. Count lead turns, all children, rework and reviews toward the authorized total.
Splitting or reclassifying an item preserves consumed budget. A parent may close with blocked
children only if it reports the missing outcomes explicitly.

## 6. Intake, risk and parallel work

### 6.1 Choose a workflow

Use the first matching question. If classification depends on a missing fact, ask an explorer for
that fact or run the smallest local check. Choose the pack from the project, attach the applicable
risk checks and identify who owns the next decision.

| # | Question | Yes -> |
| --- | --- | --- |
| F1 | Is the deliverable an answer or an assessment, not a change? | S14 (question) or S15 (against a standard) |
| F2 | Is a live system broken now? | S10 |
| F3 | Is it release/publish/deploy of existing work only? | S16 |
| F4 | No usable baseline and >= 5 capabilities? | S17 |
| F5 | Can acceptance criteria not be written from request, repo and docs? | designer stage first, then reclassify; product-dependent criteria become one batched owner question with a recommendation |
| F6 | No one-sentence method with a code reference, or unknown cause? | S5 first, reclassify from its report |
| F7 | Known security defect or failed control? | S9 |
| F8 | Deliverable is assets or content? | S12 |
| F9 | Agent behavior judged by an eval? | S13 |
| F10 | Numeric performance target or measured regression? | S8 |
| F11 | Version upgrade or schema/data-format change? | S7 |
| F12 | One uniform rule over >= 10 sites? | S3 |
| F13 | Cross-component contract that cannot be pinned, or ordered shared state? | S4 |
| F14 | Behavior-preserving? | S6 |
| F15 | Acceptance mainly visual or interactive? | S11 |
| F16 | One module, <= 50 lines, reproducible? | S1, otherwise S2 |

For incident or security work, apply the live-action and R2 boundaries as soon as the risk is
known, including during a spike. Revisit the workflow when a discovery changes the contract,
scope, budget or acceptance method. Keep the owner's selected supervisor.

### 6.2 Risk and independent evidence

| Risk | Typical change | Evidence needed |
| --- | --- | --- |
| R0 routine | Reversible local change with a direct check | Lead inspects the diff and the relevant result. A separate reviewer rarely adds value. |
| R1 elevated | Shared contract, concurrency, recovery, performance or durable format | Check the specific failure mechanism and affected callers. Use a separate check author and verifier where the project requires them, including an independent review of durable-format changes in this repository. |
| R2 critical | Credentials, spending, security boundary, data loss or irreversible external effect | Assign independent check authorship, implementation and verification where critical controls change. Pin the denial, rollback or recovery case that matters. Obtain exact authorization before a protected action. |

An independent verifier receives the requirements and actual artifact, can inspect the checks and
cannot edit the candidate. A different provider can supply another perspective if authorized.
Neither agreement nor a high reasoning effort substitutes for checking a concrete failure case.

### 6.3 Competing candidates

Use one writer by default. Consider Best-of-2 after a documented method or capability miss, or
when comparable rounds show that a different approach often succeeds after the first one fails.
Require two credible methods, a check frozen outside both candidates, and enough budget for both
attempts and selection. Shared missing requirements will break both.
For S8, S12 free local generation or S13, a third candidate may fit when a predeclared metric
ranks quality and the remaining budget covers it. Never multiply turns solely because quota exists.

Use the same contract and base revision in isolated worktrees or scratch copies. Check the
discriminator against a known bad result where feasible. Drop candidates that leave scope, edit
the independent gates or fail required checks. Apply the agreed metric, then prefer the simpler
passing change. Integrate one candidate and recheck it. If all fail the same way, revisit the
contract, check or method before spending again.

## 7. Failures, decisions and resumption

Give the current worker reproducible feedback when it can fix a local defect in context. After
two failed attempts reassess the cause. If the cause is already clear, act on it immediately.

| Cause | Next action |
| --- | --- |
| Environment, quota or transport | Verify the dependency or wait for authorized capacity. Inspect the outcome of a possible external effect before retrying. |
| Missing requirement or source | Add the missing fact and return the changed brief to the worker. |
| Scope or product conflict | Show the conflicting sources and one concrete case. The lead settles technical scope and asks the owner about product intent. Continue independent items. |
| Empirical uncertainty | Reproduce at the real entry point. Add cheap instrumentation first; ask Terra or Sonnet when choosing the observation that distinguishes the remaining hypotheses needs judgment. |
| Check accepted a wrong result | Fix the check and confirm that it rejects the known bad result. Keep the model choice. |
| Method or reasoning gap | Use a targeted computation or a Sol/Opus consultation if authorized. Return a usable method, its boundaries and an acceptance case to the original writer. |
| Same manual step needed again | Move it into an existing skill, script or operator command. Check on the next comparable task whether rework dropped. |

**Rework record.** After a rework, add four fields to the existing task record (plan entry, task
card or outcome note), not to a separate file:

- Expected: what the brief, check or procedure should have produced.
- Observed: what actually happened, with the evidence that located the cause.
- One change: the single change made where the cause arose (brief or context, check, contract,
  procedure or tool), or "proposed" when it is not made yet.
- Next comparable result: `pending` until a comparable case runs, then `helped`, `did not help`
  or `not comparable`.

Change one thing per comparable case so the result can be attributed. Change the model only after
the brief, check and procedure are ruled out.

Stop the affected path if the same failure persists after a changed approach, the required check
is unavailable or the budget is exhausted. Preserve the revision, failed check, attempted
approaches and condition for resumption. Retrying, consulting a specialist and asking for a
different supervisor are three distinct decisions. A handoff to a different supervisor requires an explicit owner selection.

Ask the owner about product acceptance, a change of mode or budget, credentials, licensing or IP
decisions, or protected external actions beyond existing authority. Give the smallest decision,
the evidence, consequences and independent work that can continue. Check any approval against
the actual action, target, revision, limits and expiry.

## 8. Briefs and handoffs

Use this short brief for any model. About 1.5k tokens is a useful starting target for a bounded
assignment. Link to the source of a material constraint instead of dropping it to fit the target.

```text
Outcome and acceptance evidence:
Workflow, risk and role:
Owned scope and allowed actions:
Source revisions, constraints and open question:
Check, budget, stop and return conditions:
```

Include model and effort when they affect the decision. A reversible lookup in the lead's current context can cost less than writing a brief.

Return the changed revision or sourced finding, checks actually run, expected and observed
behavior, unresolved decisions and what can proceed. For visual work identify the entry point,
state and viewport. For a contract conflict include a counterexample. The lead can reuse source
findings while their revisions match, and check results while the artifact, check and relevant
environment still match. Send only the needed evidence to the next worker.

## 9. Learning from real use

Record the owner-selected supervisor independently of worker role, exact model/version, provider,
observed effort, workflow, risk, reason for selection and kind of check. Retain only content-free
metadata in telemetry. Keep missing settings, quota and cost unknown. Separate a worker's
self-report, a check result, the verifier's verdict and the owner's acceptance.

For each comparable class of real work, count distinct items with observed outcomes. Compare
first-pass acceptance, rework, escaped defects and total tokens through acceptance, including
lead context, failed candidates and review. Report sample size and missing fields. Distinguish
measured token usage, estimated cost and actual billing. Versioned task rows, diagnostic events
and individual turns are different units. Prefer a cheaper route when matched outcomes support
it. For continuity with the earlier catalog, review a routing choice after about 30 assessed items
in a comparable group. Its working signals were first-pass acceptance below 70 percent on at least
20 items with reasoning errors accounting for more than a quarter of failures, or a cheaper worker
within 10 percentage points on matched work. Treat these as prompts to inspect the cases. They grant
no automatic promotion, spending or supervisor change. Use real work to refine Role behavior.

## 10. Decisions carried forward

| Design question | Decision |
| --- | --- |
| Must the lead use the most expensive model? | The owner selects Luna, Terra or Sol according to the decisions the lead will need to make. The same acceptance and authority rules apply to all three. |
| How far should work be decomposed? | Give the least expensive suitable worker a cohesive outcome it can verify. Stop splitting when briefs and integration would cost more than the work. |
| Does failure justify promotion? | Route by observed cause. A missing fact, an experiment and a contract conflict need different remedies. |
| Does more than one component require a specialist? | Count unresolved interactions. Stable interfaces can go to independent writers. One integration owner handles coupled decisions. |
| When do several candidates pay off? | Require distinct viable methods, affordable attempts and an independent discriminator. A failure percentage alone cannot select the better patch. |

## 11. Scope of the catalog

Domain knowledge belongs in packs. Keep the same role when its authority and deliverable stay the
same across technologies. Instantiate roles as the job demands. The table supplies neither a
standing council nor a requirement to run every check in a pack. Project instructions set the
applicable verification and release gates.

## 12. Applying this design

The eight engineering responsibilities are a vocabulary for future team design. Product Roles
are defined with the owner one at a time. Each needs its own agreed inputs, outputs, instructions,
permissions, tools and skills, then implementation, review and owner approval before activation.
A local model profile is evidence about staffing. Importing a developer home, prompts or agent
catalog into Runtime would violate Harness isolation. See the [Role lifecycle](../Agent-Harness.md#311-product-role-development-lifecycle).

For M2, use the separately agreed Developer and Reviewer/Tester definitions and bounded review
workflow. Their activation, live execution and the owner's final acceptance have their own gates.
Mixed-provider routing and the three supervisor modes are design targets. The initial account
targets are Codex Work, Codex Home and Claude Work. Any implementation must use Harness-owned,
versioned configuration and verified provider capabilities. See the
[M2 delivery plan](M2_DELIVERY_PLAN.md), [configuration contracts](CONTRACTS.md) and
[earlier SDLC discussion](SDLC_PIPELINES_DISCUSSION.md).
