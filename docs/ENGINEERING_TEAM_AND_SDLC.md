# Universal AI engineering team and SDLC catalog

Status: decided team design (2026-11-25), synthesized by the lead from two independent council
proposals (Opus and gpt-6.2-sol at xhigh) written from the same brief. The owner's earlier ideas were
treated as hypotheses; section 10 lists what was kept, changed or rejected and why. Thresholds and
caps are starting values to be tuned from telemetry (section 9).

Scope: any software work for one owner: games (engine and web), websites and web apps, CMS (Drupal),
agent harnesses and orchestrators, multi-agent/subagent systems, MCP servers, plugins and skills,
CLIs and libraries, data/ML/LLM features, infrastructure and operations, and maintenance (bugs,
refactors, migrations, audits).

## 1. Principles

1. **Few roles, many packs.** A role exists only when its permissions, output contract or
   independence requirement differ. Technology knowledge lives in domain packs attached at dispatch.
2. **Role and model are separate; pick the tier by total cost.** A role is behavior + permissions +
   output contract. The tier (LOW / MID / TOP) and model family are chosen per dispatch at intake by
   the lowest expected total cost (lead brief + worker + expected retries), with a one-line reason.
   Tier is never raised by a failure count.
3. **Check before code.** Every write dispatch carries a check that rejects a known-bad result
   (fails on base for new behavior; a mutation or broken variant for refactors, performance and
   evals), pinned before implementation whenever feasible.
4. **The lead decomposes until LOW can execute.** Brief and review tokens of the lead are part of the
   cost of the cheap tier and are measured.
5. **Deterministic gates first, model judgment second.** A model verdict never overrides a failed
   mandatory gate. Review depth follows risk.
6. **One writer per scope, one owner per integrated result.** Parallel only across disjoint scopes;
   competing candidates integrate exactly one whole candidate.
7. **Rework in place, then route by cause.** The cheapest recovery is the live agent plus the failing
   check output. After that, the cause code decides; a fresh dispatch of an unchanged brief is never
   made.
8. **Evidence is recorded once and reused** while its source revision is unchanged.
9. **Do not spawn below the overhead line.** Lookups of a handful of tool calls and trivial R0 edits
   already in the lead's context are done by the lead.
10. **The team decides; the owner is asked only about the escalation list** (section 7). Every other
    decision is made, recorded in one line, and work continues.

## 2. Model tiers

| Tier | Claude family | Codex family | Default use |
| --- | --- | --- | --- |
| LOW | Haiku | Luna | Default when the lead can write a complete brief (about 1.5k tokens or less) from facts it already has, or after a separable explorer:LOW pass: implementation, checks, exploration, running gates, mechanical sweeps, assets from a spec |
| MID | Sonnet | Terra | Chosen at intake for interleaved discovery (each finding changes the next edit, so no brief can be written in advance and an explorer cannot pre-collect the facts): contracts across components that cannot be pinned, empirical debug or integration loops; also interactive/visual/statistical verification, spec writing, integration ownership |
| TOP | Opus | Sol | Lead, architect, R2 review. Writes product code only under the TOP-writer test (2.3) |

A higher tier alone does not make a reviewer independent: independence comes from separate
authorship, isolated evidence and no ability to change the candidate or the gates.

## 3. Roles

### 3.1 Core roles (8)

| id | Purpose | Contract (inputs -> outputs) | Permissions | Tier | Never |
| --- | --- | --- | --- | --- | --- |
| `lead` | Intake, classification, decomposition, briefs, budgets, dispatch, integration (merging accepted work), acceptance, ledger, final report | Request, repo, packs -> item plan, briefs, accept/reject records, decision lines, report | Read all. Write coordination records and merge accepted work. Trivial product edits only: 10 lines or less, R0, already in context, existing gates suffice | TOP | Make non-trivial product edits; accept on a worker's claim; dispatch an unchanged brief fresh; ask the owner anything off the escalation list |
| `explorer` | Resolve one bounded factual question: code maps, inventories, changelog and deprecation lists, web/doc research, profiling, live-log reading | Question + source slice -> findings with file:line or URL, scope searched, inference marked separately | Read-only; probes only in disposable environments | LOW. MID when facts require running and interpreting a system | Edit project files; return dumps instead of conclusions; treat a failed search as proof of absence |
| `architect` | Decide one consequential contract, method, architecture fork or ADR; deadlock consult | Question + evidence packet + options tried -> decision, rejected options, invariants, consequences, an acceptance case LOW can run | Read-only + scratch experiments | TOP (MID for bounded contract work) | Write product code outside 2.3; take more than one consult per issue; make a product choice (route to owner) |
| `designer` | Turn intent into measurable acceptance: product/feature spec, game design, UX states, visual targets, content and asset specs | Request, product docs, references, pack -> spec with numbered criteria, states/viewports, budgets, out-of-scope list, open product questions with a recommendation | Write spec and design docs, prototypes in scratch | MID. TOP for greenfield product framing. LOW for filling an asset-spec template | Commit the owner to a product or brand choice; write production code; approve its own deliverable |
| `check-author` | Write discriminating checks before implementation: tests, repro cases, eval sets and graders, benchmarks, completeness queries, visual baselines, characterization tests | Contract + criteria (never a candidate) -> check files, fail-on-base proof (or mutation proof), frozen digest, hidden cases | Test/eval/bench paths only | LOW. MID for e2e, fault-injection, property, nondeterministic or statistical checks | Read candidate implementations; touch product code; weaken a check after seeing a candidate |
| `implementer` | Produce the change: code, config, prompts, tool schemas, docs, level data, assets, content | Brief with scope + check -> patch or assets, checks run with output, discovered facts, scope-expansion requests | Scoped write (allowed paths); local builds and tests; exclusive editor sessions (engine, Blender, CMS UI) named in the brief; generation spend only within the brief's budget | LOW. MID at intake per section 2. TOP only under 2.3 | Edit the checks it is judged by; leave scope; take outward-facing actions; use assets with unknown license |
| `verifier` | Independent acceptance and review: run frozen gates on the integrated tree, interactive/visual/a11y/playtest checks, statistical measurement, read-only risk review (security, concurrency, contracts, performance, art direction), audits | Criteria, exact candidate, check digests, risk focus -> PASS / REWORK / BLOCKED with commands, exit codes, observations, screenshots or numbers, findings with severity | Read + run; write evidence and scratch only | LOW for running gates. MID for interactive, visual, statistical, specialist review. TOP or another model family for R2 | Fix what it verifies; accept with a gate skipped or failed; read the implementer's self-assessment before its own pass; review its own work |
| `operator` | Act on live or external systems: release, publish, tag, deploy, live migration, incident observation and mitigation | Runbook + explicit authorization -> action log, before/after state, smoke and health evidence, rollback status | Observe mode: read live logs and metrics. Act mode: only the external effects named in the authorization | LOW for scripted runbooks. MID for incidents and rehearsals | Act without authorization; extend an approval to another target; improvise beyond the runbook; read or print secrets |

### 3.2 Specializations (role + pack, not new roles)

| Specialization | Composition |
| --- | --- |
| Game designer | `designer` + games |
| Level designer | `implementer` + games/level (output includes a reachability or navmesh check) |
| 3D/2D/audio artist | `implementer` + asset-pipeline (budget validation, in-engine import proof) |
| Art director | `verifier:MID` review mode + art bible |
| Playtester | `verifier:MID` + games (scripted playthrough, observations per criterion) |
| UX/visual reviewer | `verifier:MID` + web or games UI (screenshots per viewport and state) |
| Accessibility auditor | `verifier:LOW` automated scan + `verifier:MID` keyboard and screen-reader flows |
| Security reviewer | `verifier` review mode + security (MID; TOP or other family for R2) |
| Performance analyst | `explorer:MID` profiling + `verifier` statistical mode |
| Prompt engineer | `implementer` + agent-systems |
| Eval engineer | `check-author:MID` + agent-systems (eval set, graders, held-out split) |
| MCP/plugin/skill integrator | `implementer` + mcp (conformance run) |
| SEO | `verifier` + web |
| Docs writer | `implementer` + docs (commands in docs are executed by the check) |
| Data/ML engineer | `implementer` + data-ml (metric report against frozen baseline) |
| Migration engineer | `implementer:MID` + R2 |
| SRE / incident responder | `operator` observe mode + `explorer` + infra |

### 3.3 TOP-writer test

TOP writes product code only when all three hold at intake:

- (a) The method cannot be written as a brief: the written method would effectively be the patch
  (typically a dense edit under about 100 lines where every line carries an invariant: state machine,
  lock, recovery, protocol path).
- (b) One writer must resolve interacting invariants that cannot be split, and a credible independent
  verification plan exists (fault-path checks, review by another family). The mere absence of a
  pre-written test grants no authority.
- (c) A missed defect is expensive: credentials, spending, durable formats, data loss, security
  boundaries, irreversible effects.

Only (a): MID, or LOW with a check. (b)+(c) without (a): LOW or MID implements and TOP reviews
read-only. Expected rate under 5 percent of items; above 10 percent the decomposition is at fault.

## 4. Domain packs

A pack is a directory: `context.md` (conventions, architecture map, risk areas; one page), skills,
tools/MCP servers, gate commands, and `reviewer-focus.md` (invariants to challenge). The lead attaches
only the sections a role needs (implementer: context, skills, gates; check-author: context, gate
patterns; verifier: reviewer-focus, gates). Packs stack (web + cms).

| Pack | Typical roles | Acceptance gates (deterministic first) |
| --- | --- | --- |
| games | designer, implementer (code, levels, assets), check-author, verifier (playtest, perf, art) | Headless build/export; no new errors in the run log; seeded progression and save-compatibility cases; p95 frame time and memory within budget on the reference scene and target profile; asset budgets and import validation; scripted playthrough reaches each criterion; input and accessibility criteria |
| web | designer, implementer, check-author, verifier (UX, a11y, SEO, security) | Unit/API tests; browser e2e journeys; visual regression within threshold at named viewports and states (empty, error, focus); automated a11y scan with zero serious/critical; keyboard flows; LCP/CLS/INP budget on a throttled profile; no console errors; security headers and dependency audit; status, redirect and canonical behavior |
| cms (Drupal, WordPress) | explorer, implementer, verifier, operator | Clean config export/import with no unexpected diff; update hooks on a copy; role-access matrix (anonymous and roles); cache variation and invalidation; coding-standard lint; deprecation/upgrade scan; inherited config (Views displays, field storage vs instance) diffed against siblings |
| harness / orchestrator | architect, implementer:MID for state machines, check-author:MID, verifier:TOP for Keep-list areas | State-transition tests; crash/restart reconciliation and idempotency; duplicate and stale results; revoked approval; writer isolation (no ambient homes, credentials, hooks, MCP); spending-guard tests; durable-format round trip; cancellation; quota and retry exhaustion |
| agent-systems (multi-agent, subagents, prompts) | architect, implementer (prompt engineer), check-author (eval engineer), verifier statistical | Handoff schema validation; lost/duplicate/stale message cases; turn, loop, delegation and budget caps enforced by tests; eval pass rate at target with an interval over N repeats; held-out floors; cost and turns per task within budget; sampled trace review |
| mcp (servers, plugins, skills) | explorer, implementer, check-author, verifier | Discovery and conformance round trip (initialize, list, call); input/output schema validation; malformed input, denied permission, timeout and cancellation cases; secret redaction; path/permission boundaries; manifest validation; install, update and removal in an isolated host; skill trigger eval (should and should not trigger) |
| data-ml (data, ML, LLM features) | explorer, implementer, check-author, verifier | Versioned dataset and split; schema and leakage checks; metric vs frozen baseline with interval and slice floors; reproducible seed; cost and latency per call within budget; fallback behavior |
| infra | architect, implementer, operator, verifier (R2) | Plan/dry run with no unexpected destroy or replace; policy lint; secret scan; idempotent re-apply; drift check; rehearsal and tested rollback on staging; health probes and post-change observation |
| cli-lib (default) | implementer, check-author, verifier | Public API/command diff reviewed; exit codes and streams; compatibility with existing callers; install from the built artifact; doc examples executed; full platform matrix on release only |

## 5. SDLC catalog

Notation: `role:TIER`. "Lead-accept" = the lead reads the diff and confirms the gates ran on the
integrated revision, then writes one ledger line. Cap = maximum fresh implementer dispatches per item
(candidates count; env fixes and in-place rework do not). Every item also has a token budget set at
intake at 3 times the estimate (in-place rework counts toward it); the first limit reached stops the
item. Risk modifiers R1/R2 (section 6) add gates to any SDLC.

| ID | SDLC | Trigger (measurable) | Stages | Check: who, when | Parallel / Best-of-N | Cap |
| --- | --- | --- | --- | --- | --- | --- |
| S1 | Point fix | One module, interfaces unchanged, reversible, expected diff <= 50 lines, defect reproduces or behavior directly checkable | implementer:LOW writes repro, shows fail on base, fixes, runs pinned gates -> lead-accept (a trivial R0 edit already in context is done by the lead) | Implementer writes it first (fail-on-base log in report); under R1/R2 check-author:LOW writes it before dispatch | None, N=1 | 3 |
| S2 | Contracted feature | 1-3 components; lead can write signatures, data shapes, error cases now; criteria measurable | designer:MID if criteria missing -> lead writes contract -> check-author:LOW tests + 1-2 hidden cases, fail on base, frozen -> implementer:LOW per disjoint slice -> integration (lead merge, or implementer:MID for glue) -> verifier:LOW -> lead-accept | check-author before implementation | Up to 3 disjoint slice lanes; Best-of-2 on one slice only if eligible (section 6.3) | 6 |
| S3 | Mechanical sweep | >= 10 sites, one rule stateable as a pattern, exceptions <= 10 percent | explorer:LOW inventory with counts and exceptions -> implementer:LOW one exemplar, lead approves -> codemod (preferred) or LOW shards per directory -> verifier:LOW | Lead writes completeness query before fan-out (old count 0, new count = inventory) + full suite | Shards; no Best-of-N; exceptions become S1 items | 3 codemod, 2 per shard |
| S4 | Integration change | Contracts across >= 2 components must change and cannot be pinned without design, or shared state with ordering/lifecycle/recovery | explorer:LOW per component -> architect:TOP decision/ADR -> owner only if product or irreversible -> lead freezes contract and order -> check-author:MID contract and e2e/fault tests, fail on base -> implementer:MID owns integration; frozen pieces become S2 children on LOW -> verifier:MID -> R1/R2 review | check-author before integration | Children only; one integration writer; no Best-of-N on the whole | 6 (children keep own caps) |
| S5 | Spike | No one-sentence method with a code reference, unknown cause, or no discriminating check can be written yet | Lead names 2-4 distinct hypotheses, the measurement and a turn box -> one probe first (explorer:LOW or implementer:LOW in throwaway worktree; MID for empirical debug loop), a second distinct probe only if it can change the decision -> lead selects by measurement; architect:TOP only for a judgment tradeoff | Measurement defined before probes | Max 2 probes per round, 1 round; spike code never merged | 2 |
| S6 | Refactor (behavior-preserving) | No behavior change intended, more than one file, not a uniform rule | explorer:LOW maps callers -> check-author:LOW characterization/differential tests passing on base, mutation proof -> implementer:LOW (MID if module boundaries move) -> verifier:LOW | Before edits | Disjoint components only | 6 |
| S7 | Migration / upgrade | Dependency, framework, runtime or platform version change; schema or data format change; CMS major upgrade | explorer:LOW break list from changelogs/deprecation scans -> architect:TOP for data migrations or framework majors -> check-author:MID migration test on representative fixture/data copy + interrupted rerun + rollback check -> deprecations as S3 child, rest as S2 children, data script by implementer:MID -> verifier:MID dry run forward and back on a copy -> operator cutover only with authorization (S16) | Before rehearsal | Independent inventory lanes; one migration writer; no Best-of-N | per child; data script 4 |
| S8 | Performance | Numeric target or measured regression (frame time, p95 latency, LCP, memory, build time, cost) | check-author:LOW harness + budget assertion -> verifier:LOW baseline distribution (N runs, variance) -> explorer:MID profiles and ranks hotspots -> implementer:LOW known fix or MID empirical tuning per hotspot -> verifier statistical comparison + correctness suite | Workload, environment, sample count, target pinned before edits | Best-of-N up to 3 per hotspot (frozen numeric check ranks candidates) | 6; stop at target or after 2 hotspot rounds with < 5 percent gain |
| S9 | Security fix | Known weakness with an exploit path or a failed control. Always R2 | explorer:LOW confirms and searches variants (verifier:TOP if exploit analysis is non-trivial) -> check-author:MID exploit test, variant cases and legitimate-use cases, fail on base -> implementer:LOW or MID -> verifier:TOP or other family, independent -> full suite | Before remediation | None | 4 |
| S10 | Incident / hotfix | Live system broken now: outage, data at risk, failed deploy, SLO breach | operator:MID observes, explorer:LOW traces recent changes -> lead pins health probes, abort and rollback signals -> rollback preferred if runbook and authorization exist, else compressed S1 by implementer:MID -> verifier confirms recovery -> operator deploys under pre-authorized incident runbook or owner authorization | Repro in a 30-minute box, else symptom smoke check; lasting regression check added after stabilization | Parallel evidence collection only; one action owner | 3, then rollback or owner |
| S11 | UI / visual | Acceptance is mainly rendered appearance or interaction | designer:MID lists references, states, viewports -> check-author:LOW interaction tests, visual baselines, a11y scan -> implementer:LOW, or MID for a live browser/engine tuning loop -> verifier:MID interactive pass (viewports, states incl. empty/error/focus, keyboard) -> lead views screenshots | Before implementation | Best-of-2 only when a frozen visual baseline exists (taste is not a check) | 6 |
| S12 | Content / assets | Deliverable is assets or content: models, textures, sprites, audio, animation, levels, CMS content, copy, localization | designer:LOW/MID asset spec and rubric with one example -> check-author:LOW schema, budget, naming, import, license checks -> implementer per asset or batch (LOW scripted, MID editor work needing visual judgment), verified sample first -> verifier:MID in-engine or in-target check -> verifier review mode for art direction per batch | Before production | Per asset/batch after a verified sample; Best-of-N up to 3 only for free local generation | 3 per asset |
| S13 | Agent / prompt / eval iteration | Change to agent behavior (prompts, tool schemas, routing, skills, LLM feature quality) judged by an eval | explorer:LOW localizes failures from traces -> check-author:MID eval cases and graders with held-out split -> verifier:LOW baseline -> implementer:LOW or MID changes prompt/tools -> verifier statistical N repeats with interval -> verifier:MID reads sample of failing traces | Before the change; held-out split hidden from implementer; eval author is not the prompt author | Best-of-N up to 3 prompt variants (frozen eval ranks them) | 5 rounds; stop at target or 2 rounds without significant gain |
| S14 | Research report | Deliverable is a sourced answer, comparison or recommendation; no system change | Lead states the questions and what evidence settles them -> explorer:LOW per independent source family (max 3) -> lead synthesizes, spot-checks decisive claims -> architect:TOP only on conflicting evidence or a judgment call | Claim coverage and source quality defined before collection | Parallel by source | 1 round + 1 follow-up |
| S15 | Audit | Assess an existing system against a standard: security, a11y, performance, quality, licenses, upgrade readiness | Lead pins scope, controls, severity criteria -> verifier:LOW runs scanners -> verifier review mode per dimension (MID; TOP for security and R2) -> lead verifies every high-severity finding | Controls pinned before inspection | Disjoint surfaces; auditors independent of the audited work; no fixes inside the audit (findings become S1/S2/S9 items) | 1 pass per dimension |
| S16 | Release | Package, publish, tag, deploy or cut over existing work | verifier:LOW release gates (full suite, clean build, install from built artifact) -> implementer:LOW changelog and version bump -> operator:MID rehearsal, rollback plan exists -> lead checks authorization -> operator executes runbook -> verifier smoke and health over the observation window | Target identity, smoke/health gates, abort triggers pinned before rehearsal | One action owner | 2 runbook attempts, then rollback and report |
| S17 | Greenfield / MVP (composition) | New product or repo, or >= 5 features with no usable baseline | designer:TOP minimum journey and product spec; one batched owner request for open product choices -> S14 or S5 for stack choice -> architect:TOP architecture and skeleton contract -> implementer:MID walking skeleton end to end with CI gates (S4-like) -> waves of S2 (+ S11, S12) -> light S15 -> S16 if delivery needs release | check-author:MID pins milestone acceptance and clean-start journey before the first slice | One working vertical slice first, then parallel at stable boundaries | Parent 5 direct + children's own caps |

Composition rule: a parent item tracks children; each child has exactly one SDLC and its own cap.
Splitting or reclassifying never resets a consumed cap. A parent closes when all children are
accepted or blocked with a recorded reason.

## 6. Intake classifier and risk

### 6.1 Classifier (first match sets the primary SDLC)

If the lead cannot answer a question within 5 tool calls, it dispatches explorer:LOW with an
inventory brief, then resumes. All answers are recorded in telemetry.

| # | Question | Yes -> |
| --- | --- | --- |
| F1 | Is the deliverable an answer or an assessment, not a change? | S14 (question) or S15 (against a standard) |
| F2 | Is a live system broken now? | S10 |
| F3 | Is it release/publish/deploy of existing work only? | S16 |
| F4 | No usable baseline and >= 5 capabilities? | S17 |
| F5 | Can acceptance criteria not be written from request, repo and docs? | designer stage first, then reclassify; product-dependent criteria become one batched owner question with a recommendation |
| F6 | No one-sentence method with a code reference, or unknown cause? | S5 first, reclassify from its report |
| F7 | Exploitable weakness or failed control? | S9 |
| F8 | Deliverable is assets or content? | S12 |
| F9 | Agent behavior judged by an eval? | S13 |
| F10 | Numeric performance target or measured regression? | S8 |
| F11 | Version upgrade or schema/data-format change? | S7 |
| F12 | One uniform rule over >= 10 sites? | S3 |
| F13 | Cross-component contract that cannot be pinned, or ordered shared state? | S4 |
| F14 | Behavior-preserving? | S6 |
| F15 | Acceptance mainly visual or interactive? | S11 |
| F16 | One module, <= 50 lines, reproducible? | S1, otherwise S2 |

Then set: **risk** (6.2), **check feasibility** (if no fail-on-base check can be written first,
writing it is the first task; if impossible, e.g. race, crash window, security property, apply S4
handling and the TOP-writer test), **packs** (from touched paths and stack files: engine project,
composer/package manifests, IaC, MCP manifest), **tier per dispatch** (LOW if a complete brief of
about 1.5k tokens can be written now; explorer:LOW first if the missing facts are separable, then LOW;
MID if discovery is interleaved with edits; TOP only under 3.3) with a one-line reason, and the item's
token budget (3 times the estimate).

Reclassify when a scope-expansion request arrives, a spike report arrives, the diff exceeds twice the
estimate, or the token budget is overrun.

### 6.2 Risk modifier

| Level | Trigger | Added gates |
| --- | --- | --- |
| R0 routine | Reversible, local, direct observable check | Lead review + gates |
| R1 elevated | Public or shared contract, durable format, concurrency, recovery, performance budget, privacy boundary | check-author separate from implementer; verifier >= MID; negative cases; tested recovery path for persistent changes |
| R2 critical | Credentials, spending, data loss, security boundary, irreversible or outward-facing effect | Separate check-author, implementer and verifier; verifier TOP or another model family; rollback check where state changes; fresh owner authorization for any protected execution |

### 6.3 Best-of-N admission and selection

- Default is sequential: at a 10 percent failure rate sequential retry costs about 1.1 dispatches,
  parallel N=3 costs 3, and failures caused by the brief are shared by all candidates anyway.
- Admit Best-of-2 for a bounded slice only when an independent check-author produced a discriminator
  before candidates, it rejects a known-bad variant, it is frozen and scored outside candidate control, and either
  telemetry shows p_sample >= 0.3 for that cell or the item already failed once with `method` or
  `capability`. Candidates get distinct named approaches and isolated copies of the same baseline.
- N up to 3 only where a frozen metric ranks quality, not pass/fail: S8, S12 local generation, S13.
- Selection: drop candidates that fail a gate, leave scope, edit checks or branch on test inputs; rank
  the rest by the predeclared metric, then smallest change, then no new dependencies, then candidate
  id. Integrate one whole candidate and rerun all gates. All candidates fail the same way = brief or
  decomposition defect, never a reason to raise N.

## 7. Autonomy and failure protocol

Step 1, once per failure: **rework in place**. The live agent receives the failing check output and
the criterion it misses. This is new evidence with warm context; it is not a fresh dispatch and does
not count toward the cap, only toward the token budget.

Step 2, if rework fails: the lead reads the diff, check output and report and assigns exactly one
cause code:

| Code | Meaning | Next action | Counts to cap |
| --- | --- | --- | --- |
| `env` | Tooling, flaky or wrong check, quota, transport | Fix environment or check (check-author repairs and re-freezes); rerun | No |
| `brief_gap` | A fact the lead had or could have found was missing | Add it; fresh dispatch at the same tier | Yes |
| `scope` | Work outside owned area, or conflicting requirements | Re-decompose; a conflict traced to two authoritative sources goes to the owner | Yes |
| `method` | Reasonable approaches failed, cause unknown | S5 probe or one architect consult, then a materially different brief | Yes |
| `capability` | Brief complete, check valid, reasoning error | One attempt one tier up (LOW -> MID) with the same brief + failure packet; at most once per item; TOP writing stays an intake decision | Yes |

Stop rules:
- The same failure signature (same check and assertion) after a changed brief ends that path.
- One re-plan per item, only on new evidence (spike report or consult).
- At the cap or ceiling the item closes `blocked` with a partial ledger (attempts, codes, recommended
  decision). Independent items continue. The owner sees it in the final report, not mid-run, unless
  the blocker is on the escalation list.
- The run stops when every item is accepted or blocked, the quota pacing threshold is reached (finish
  in-flight work, record status), or an escalation item blocks all remaining work.

Advisor (architect) consult, one per issue: `method` code; a contract, data-model, concurrency or
migration decision that is costly to reverse; conflicting reviewers or evidence; R2 design. A
deadlock consult on a higher-cost model only after an architect consult failed and under its budget
rule.

Owner escalation list (nothing else goes to the owner):
1. Product intent that changes acceptance.
2. Spending money, paid APIs, or quota-consuming probes beyond the authorized budget.
3. Irreversible or outward-facing actions: push to protected branches, deploy, publish, data deletion,
   external messages, vulnerability disclosure.
4. Credentials and secrets.
5. A genuine requirements conflict traced to two authoritative sources.
6. License or IP risk for third-party assets or dependencies.

An owner request is batched and contains: decision, options, recommendation, evidence checked,
consequence of a wrong choice, work continuing meanwhile. An approval binds action, target, artifact
revision, limits and expiry, and is rechecked right before execution.

Decision record, one line each in the project plan or decision log:
`DEC-<n> | question | choice | one-line reason | evidence refs | reversible y/n | decided by lead/architect/owner`.

## 8. Token efficiency

Brief (target <= 1.5k tokens for LOW; longer means the decomposition is too coarse):

```text
GOAL: one outcome.       CLASS: Sxx + risk + packs + tier reason.   ITEM: id, attempt k of cap.
CONTEXT: paths with line ranges, established facts with source revision, pack sections to read.
SCOPE: write paths; read boundaries; invariants to preserve.
CHECK: command, digest, fail-on-base evidence; files the worker may not touch.
DONE: numbered criteria.  STOP: cap, time/turn box, when to return needs_decision.
RETURN: handoff schema below.
```

Handoff (every role): outcome (done / partial / blocked / needs_decision); summary <= 10 lines;
changed paths; each check as exact command, exit code and 20-line tail; facts discovered with source
and revision; open issues; scope-expansion requests; one decision request when needs_decision.

| Role | Reads | Must not read |
| --- | --- | --- |
| implementer | Brief, listed ranges, pack context and skills | Other lanes' diffs, whole plan docs, review threads, hidden cases |
| check-author | Contract, criteria, existing tests, pack gate patterns | Any candidate implementation |
| verifier | Criteria, exact candidate/diff, check digests, reviewer-focus | Implementer's self-assessment before its own pass |
| explorer | Its source slice | (unrestricted within the slice; returns conclusions, not dumps) |
| architect | Evidence packet, options tried | Raw logs beyond the packet unless requested |
| operator | Runbook, exact target, authorization record | Secrets (uses scoped handles only) |

Evidence reuse: facts keyed by (path, blob hash), check results by (tree hash, check digest); valid
until the key changes. Spike and audit reports live in the ledger and are cited by id.

Do not spawn when: a lookup or read takes <= 5 tool calls with a known target; steps are dependent
micro-steps; the brief would cost more than the work; the change is R0 and the lead can inspect it.
Reuse a live worker for related follow-up. One review pass per integrated package, not per micro-diff.

## 9. Telemetry and tuning

Per dispatch (no prompt text, tool arguments, outputs, paths or credentials):
- Identity: run, item, parent item, dispatch, comparison group.
- Routing: SDLC, F-answers, risk, packs, role, requested and observed tier, model family, effort,
  tier reason, brief revision.
- Attempt: index, candidate index and N, check id and digest, fail-on-base flag.
- Cost: lead tokens for brief and review, worker tokens in/out/cached, wall time, tool calls.
- Result: outcome (accepted / reworked / rejected / abandoned / blocked), verified by (lead, verifier,
  none), cause code, failure-signature hash, rework rounds, owner-escalation flag.
- Escapes: a later fix links back to the original dispatch as an escaped defect.

Metrics per cell (SDLC, pack, role, tier): first-pass verified acceptance, cost per accepted item
including failed attempts and lead overhead, cause-code mix, p_sample from real Best-of-N rounds,
escaped-defect rate. Unknowns stay unknown; estimates carry provenance.

Tuning (Beta estimates per cell, pool similar cells, review every 30 assessed items in a group):
- Raise a cell's default tier when LOW first-pass acceptance < 70 percent over >= 20 observations and
  `capability` exceeds 25 percent of its failures.
- Lower a cell when matched runs show the lower tier within 10 points.
- Enable Best-of-N for a cell only at p_sample >= 0.3.
- Move the S1 size limit and the S3 site count toward where acceptance drops; shorten a cap when
  attempts beyond the median almost never convert; drop in-place rework for a cell that converts less
  than 30 percent of the time; recalibrate the budget multiplier and the 1.5k brief threshold from
  estimate error and acceptance.
- No routine calibration reruns. The natural experiment is the `capability` tier-up (same brief, next
  tier): its outcome tests the "failure is a brief failure" hypothesis per class at no extra cost.
  Matched comparisons only when a routing change would move material usage, one rule at a time.

## 10. Decisions on the owner's hypotheses

| Hypothesis | Decision | Reason |
| --- | --- | --- |
| LOW can do any well-specified task | Changed: LOW is the default only when the lead can write a complete brief of about 1.5k tokens from facts it has | The TOP lead pays for every LOW brief; the tier is chosen by total cost. A complete brief removes ambiguity, not reasoning errors; the claim is tested by `capability` outcomes |
| Failure is the lead's failure | Changed to a measured hypothesis | As stated it cannot be disproved; cause codes and tier-up outcomes measure it |
| No escalation ladder | Kept | A failure count says nothing about the cause; only `capability` moves the tier, once |
| MID up front for "many components" | Changed | Component count is a weak signal; if the lead can write the interfaces it decomposes to LOW. MID is for interleaved discovery (unpinnable contracts, empirical loops) and interactive/visual/statistical work |
| TOP never edits code outside the exception | Changed | The lead does trivial R0 edits already in its context; a fresh worker re-reading the files costs more than the edit |
| Never rerun an unchanged brief | Changed | One in-place rework with the failing output comes first (new evidence, warm context, cheapest); a fresh dispatch of an unchanged brief stays forbidden |
| Cap by dispatch count | Changed | A token budget (3 times the estimate) is added: one MID loop can cost more than six LOW runs |
| No senior (TOP) implementer at all | Rejected | A narrow intake-time exception (3.3) is cheaper and safer than an architect sketch handed to LOW for dense invariant code |
| Best-of-N at ~10 percent failure | Rejected | 10 percent is a retry threshold; correlated failures make parallel candidates low value; admitted only under 6.3 |
| Explorer council under uncertainty | Changed | One explorer per independent source, not a standing council |
| recovery-engineer, senior-engineer, scout roles | Removed | Tier is a dispatch parameter; inventory is a style of brief |
| Lead tier | Lead stays TOP | Decomposition and brief errors are the most expensive failure; revisit if telemetry shows lead cost dominating S1 items |

## 11. Deliberately excluded

- One role per technology (packs carry that knowledge; role count stays flat as domains grow).
- Separate security, performance, a11y, SEO, docs, asset and review roles (same permissions and
  contracts as verifier or implementer; they are specializations).
- PM/scrum roles and ceremonies (lead and designer cover them; ceremonies produce no checks).
- Standing councils, routine audits, automatic tier promotion.
- A workflow engine or configurable DAG runtime now: the catalog is lead guidance plus telemetry; an
  SDLC becomes product code only after data shows it recurs and differs from the others.
- Shared memory as authority: blackboards and memory graphs are derived context; the ledger and git
  are authoritative.

## 12. Applying this

- Claude team: `~/.claude/skills/team-lead` routing maps to this catalog (haiku-worker = implementer/
  check-author/explorer LOW, sonnet-worker = MID, opus-specialist = architect and R2 verifier).
- Codex team (`codex-agent-control-plane`): merge engineer, recovery-engineer and senior-engineer into
  one implementer with a tier parameter, merge scout into explorer, and fix the drift between
  `profiles/TEAM.md` and the TOML profiles.
- Agent Harness product: M2 keeps its approved Developer -> Reviewer/Tester sequence (S1/S2 without
  Best-of-N); SDLC variants become product templates only after M3 and telemetry evidence.
- Source proposals: [SDLC_PIPELINES_DISCUSSION.md](SDLC_PIPELINES_DISCUSSION.md) (first round) and
  the second-round council answers summarized here.
