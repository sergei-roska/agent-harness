# Escalation, Best-of-N and pipeline variants: discussion record (2026-11-25)

Status: discussion record, NOT a decision. Nothing here changes Harness behavior, roles or the team
routing. Two independent answers (Opus xhigh and gpt-6.2-sol xhigh) to the same question are kept
verbatim below; the owner decides what to adopt.

## The owner's positions

- A low-tier model can execute any well-specified task given enough context; a failure is formally a
  failure of the lead (brief or decomposition).
- With an independent discriminating test and a per-attempt failure rate around 10 percent, Best-of-N
  on the low tier is acceptable.
- A middle-tier model is chosen up front when the work must account for interaction among many
  components, never as a retry after failure.
- Escalation of developers to stronger models after failed attempts should go. The lead decomposes
  on intake; under uncertainty it convenes explorers; if the open question is the method, it probes
  with several cheap models or runs Best-of-N.
- The harness needs an SDLC-like layer with several pipeline variants (simple, complex, global,
  pointwise).

## Comparison (lead's summary)

Both answers agree:
1. Drop the failure-count escalation ladder. recovery-engineer is just an implementer plus a failure
   packet. The tier is chosen at intake, which matches the Role + Agent split of the Harness.
2. Best-of-N is weaker than assumed: failures caused by the brief are shared by all candidates.
   Sequential retry at 10 percent costs about 1.1 dispatches versus 3 for parallel N=3 (Opus). If the
   second candidate fails where the first failed 80 percent of the time, the gain at p=10 percent is
   2 points, not 9 (Sol). 10 percent is a retry threshold, not a Best-of-N threshold.
3. Best-of-N needs a check written before any candidate, by someone other than the candidates, shown
   to fail on base and frozen; select among candidates passing every check by smallest patch;
   integrate one whole candidate. No Best-of-N for cross-cutting changes (one integrator).
4. A top-tier implementer stays only as a narrow exception chosen at intake, never after failure
   (roughly: method cannot be written as a brief, no discriminating test can be written first,
   a missed defect is expensive).
5. Cut mandatory explorer councils, routine audits, automatic tier promotion, and any workflow
   engine in the Harness for now. Start with a classifier table in the lead instructions plus
   telemetry fields. M2 stays Developer -> Reviewer/Tester.
6. There is no per-tier outcome data yet; any threshold is a hypothesis.

They differ:
- Pipelines: Sol has four (point fix, standard feature, cross-cutting, spike); Opus has five
  (adds mechanical sweep) plus a risk modifier.
- After failure: Sol allows one diagnosis pass and one materially changed follow-up. Opus assigns a
  cause code to every failure (env, brief_gap, scope, method, capability), allows a higher tier only
  for the capability code, and caps an item at 6 implementer dispatches.
- When to use the middle tier: Sol says when implementation must coordinate coupled components. Opus
  says "several components" is the wrong criterion (if the lead can write the interfaces, it
  decomposes to the low tier); the real criterion is that contracts cannot be fixed at intake, or the
  work is an empirical debug loop.
- Who writes the check: Sol says the lead pins it or a separate writer owns it; Opus says the verifier
  writes it before implementation (a change to the verifier contract).
- Roles: Opus proposes merging engineer, recovery-engineer and senior-engineer into one implementer
  with a tier parameter, and scout into explorer; it also found drift between profiles/TEAM.md and
  the TOML profiles in the other project.

Where both push back on the owner's premises:
- "Any failure is the lead's failure" cannot be disproved as stated (Opus). Test it by sampling about
  one in four failures: rerun the identical brief, then with added facts, then one tier up; if the
  capability code exceeds about 25 percent of a class's failures, the premise is refuted for it.
- The brief for the cheap tier is paid for by the top-tier lead; count those tokens.
- A mandatory explorer council is not a mechanism; use one explorer per independent source.

## Decisions the owner must make

1. Allow a top-tier writer at intake under the three-condition test, or forbid it and accept
   "architect sketches, low tier applies" for dense edits in risk areas.
2. The per-item cap (Opus proposes 6) and what happens at the cap (hand to the owner or finish with
   a partial result).
3. Latency versus quota preference; this decides when parallel Best-of-N is allowed.
4. Whether to spend quota on the sampled rerun protocol.
5. Whether pipelines become Harness product behavior after M3 or stay guidance for the teams.
6. For risk areas, whether the test author must be a different tier or model family.

Lead's proposal (not applied): adopt the common core as lead rules without code: remove the ladder,
one implementer role with the tier set at intake, cause codes with a per-item cap, a classifier table
(point fix, contracted feature, mechanical sweep, integration change, spike, risk modifier), and
telemetry fields; keep Best-of-N rare; keep a top-tier writer only as the narrow intake exception.

## Question given to both models

The exact text is in [SDLC_PIPELINES_QUESTION.md](SDLC_PIPELINES_QUESTION.md) (context, the owner's
positions, six numbered questions, return format).

## Answer 1: Opus xhigh (verbatim)

CONCLUSION
Agree on dropping escalation after failure. Merge engineer, recovery-engineer and senior-engineer into one implementer role, with the model tier picked at intake. That is the same split as the Harness Role + Agent model. I disagree with three premises:
(a) "Luna/Haiku can do any well-specified task" cannot be disproved as stated, because any failure can be blamed on the brief afterwards. It also hides that the brief is paid for by the top-tier lead.
(b) It works against Best-of-N: a failure caused by the brief is shared by all N candidates.
(c) At about 10% failure, retrying one at a time costs about 1.1 dispatches, while N=3 in parallel costs 3. So 10% is a threshold for retry, not for Best-of-N.
A top-tier writer stays only for a narrow class chosen at intake. I propose five pipelines plus a risk modifier, starting as lead guidance and telemetry fields rather than Harness product code. There is no data yet to tune any threshold.

1. STRONGER-MODEL IMPLEMENTER
Keep it only as an intake-time choice, never as a step after a failure. Assign Sol/Opus to write at intake only if all three hold:
 a) Brief equals code. A lower tier could only execute the brief if it contained the solution. Test: the lead cannot state the method as steps plus interfaces in about one page, or the change is a dense edit (under about 100 lines) in a state machine, lock, recovery or protocol path where each line carries an invariant.
 b) No check that tells a correct candidate from a wrong one can be written before implementation (races, crash windows, ordering, security properties). Then neither test-first retry nor Best-of-N can filter candidates.
 c) A missed defect is expensive: credentials, Spending Guard, durable formats or data loss (the Harness Keep list), or irreversible effects.
Only (a) holds: Terra, or Luna with a test. (b) and (c) hold without (a): Luna/Terra implement and Sol reviews read-only.
Why the role cannot simply disappear in project 2: the coordinator is read-only, so senior-engineer is the only path for Sol code into the tree. The alternative, architect writes a patch sketch and engineer applies it, pays the same Sol tokens plus a lossy handoff, and is worst for exactly the dense-edit class. In the Claude team this is opus-specialist with an explicit write scope; no new role is needed. Expected frequency is a few percent of items. Above about 10%, the decomposition is the problem.
Terra up front: correct principle, wrong criterion. "Several components" contradicts your own premise: if the lead can write the interfaces, it decomposes and gives each piece to Luna. The real criterion is that the contracts across components cannot be fixed at intake (they have to be designed together), or the work is an empirical debug loop.

2. WHEN LOW-TIER ATTEMPTS FAIL
recovery-engineer as a separate role: no. It is engineer on Terra plus a failure packet. After every failed attempt, before re-dispatching, the lead assigns one cause code from the diff, the check output and the report:
- env (tooling, flaky check): fix it; the rerun does not count.
- brief_gap (a fact the lead had or could have looked up was missing): add it, rerun at the same tier.
- scope (scopeExpansion, edits outside the owned area, conflicting requirements): re-decompose. A conflict between requirements goes to the owner.
- method (the worker tried reasonable approaches; the cause is unknown): run P5, meaning an explorer or one architect consult, then re-brief.
- capability (the brief was complete; reasoning error such as a wrong invariant, a loop, or a misapplied method): one attempt one tier up, same brief plus the failure packet. This is the only legitimate "recovery" dispatch.
Rules: never rerun an unchanged brief at the same tier. At most one tier change per item, one advisor consult per issue, one Best-of-N round per item. This matches the existing team-lead ladder, except that changing tier requires a capability code.
Stop conditions:
- Hard cap of 6 implementer dispatches per item; candidates and rework rounds count.
- The same failure signature (same failing check and assertion) after a changed brief ends that path.
- All N candidates failing the same way counts as a brief or decomposition defect, never as a reason to raise N.
At the cap, send a partial ledger to the owner: attempts, cause codes, one recommended decision. Project 2 already has the evidence and recurrence guards and the partial ledger; only the per-item cap and the cause code are new.

3. PIPELINES
P1 Point fix. Intake: 1 module, interfaces unchanged, expected diff under about 50 lines, the bug can be reproduced.
 Flow: Luna writes a reproduction, shows it fails on base, fixes, and the pinned checks run. The lead reads the diff.
 Test: written by the implementer; the lead confirms it fails on base. N=1; on failure, use section 2. Review: the lead only.
P2 Contracted feature. Intake: 1-3 components, and the lead can write signatures, data shapes and error cases now.
 Flow: contract, then a test wave BEFORE implementation, then Luna implementers in disjoint scopes (parallel lanes), then integration, pinned checks, verifier review of the diff against the criteria, then the lead.
 Test: written by the verifier (not the implementer), frozen by digest, must fail on base, with 1-2 hidden cases not shown in the brief. This changes the verifier contract, which today only runs in a later wave.
 Best-of-N: only for a single scope in a class with a failure history, N=2-3, each candidate given a different approach in its brief.
P3 Mechanical sweep. Intake: 10 or more sites, one uniform rule, no judgment per site.
 Flow: scout inventory with counts, one example change reviewed by the lead, then preferably a codemod script written by Luna and run once. Otherwise one Luna per disjoint directory shard.
 Test: a completeness query (old-pattern count 0, new count equals the inventory) written by the lead before the fan-out, plus the full suite. No Best-of-N; retry failed shards only.
P4 Integration change. Intake: the contracts across 2 or more components must change and cannot be fixed without design, or the components share state with ordering, lifecycle or recovery interactions.
 Flow: explorer map, then one architect decision (Sol, read-only) with alternatives, then the owner if the choice is a product decision or irreversible, then the lead writes the contract and the order of work. Terra owns the integration package from the start and may hand pieces down to Luna.
 Test: verifier tests from the contract, written before integration. No Best-of-N on the whole; components can run as P2 once the contract is frozen. Sol writes only under the section 1 test.
P5 Spike. Intake: the method, or the cause of a failure, is unknown. Output is a decision or a reproduction; the spike code is never merged.
 Flow: the lead first names distinct approaches and the measurement setup. Then 2-4 Luna spikes in throwaway worktrees, one approach each, or one Terra for an empirical debug loop, with a turn cap and one round.
 Selection: the lead picks by measurement. The architect is called only if the choice is a judgment (an irreversible tradeoff) rather than a measurement. The result becomes a P1, P2 or P4 brief.
Risk modifier (any pipeline): applies to Keep-list areas, concurrency and recovery. The test author is not the implementer, the reviewer is at least as strong as the author, and a migration needs a rollback check. Migration is P4 plus this modifier, not a separate pipeline.
Classifier, run at intake; record the features:
 F1 Method known (the approach fits in one sentence with a code reference)? If not, P5.
 F2 Uniform rule over 10 or more sites? Then P3.
 F3 Can the contract be written now? If not, P4.
 F4 One module, under about 50 lines, reproducible? Then P1; otherwise P2.
 F5 Risk area? Apply the modifier.
 F6 Can a test that fails on base be written before implementation? If not, make writing it the first task. If it is impossible (race, crash, security property), use P4 handling and the section 1 test.
 Reclassify when scopeExpansion appears or a P5 result arrives.

4. BEST-OF-N CORRECTNESS
- Correlation: P(all N fail) is about p_brief + p_sample^N, where p_brief is the part of the failure rate caused by the brief and p_sample the part from random variation. Example: p = 0.10, of which 0.07 is caused by the brief. N=3 leaves about 7% failure at 3x cost, while fixing the brief removes those 7 points almost for free. Variety has to come from the brief (named, distinct approaches), not from resampling one prompt. The current team-lead rule requires "approaches are distinct"; your new position drops that condition.
- Cost: retrying one at a time at p = 0.10 costs 1 + p + p^2, about 1.11 dispatches, and leaves the same residual failure as N=3 in parallel at 3.0. Parallel pays off only when p_sample is about 0.3-0.5 or higher and wall-clock time matters, or when several passing candidates differ in a measurable quality worth ranking.
- Keeping the check independent and hard to game: the test is written before any candidate exists, by someone other than the candidates, shown to fail on base, and frozen. Test files stay outside the candidates' allowedFiles, and the pinned checks run outside their control; project 2 already refuses out-of-scope patches and pins checks. Hidden cases catch special-casing; reject any diff that branches on test inputs.
- Selection rule: drop every candidate that fails a pinned check, touches files outside its scope, or edits tests. Among the rest, use a fixed order declared in advance: fewest changed lines and files, then no new dependencies, then the earliest finished. Integrate exactly one candidate, never pieces of several, and rerun all checks on the integrated tree. Agreement between candidates is not evidence.
- Cross-cutting (global) changes: no Best-of-N, because candidates for the same files conflict. In project 2, writers in one wave must have pairwise disjoint allowedFiles (wave_scope_overlap), so Best-of-N would need a new "alternative lanes, integrate one" mode. Defer it until data shows a task class with p_sample of 0.3 or more.
- Cost blow-up: N is at most 3, one round per item. Losing candidates are discarded, not repaired, and all of them count toward the per-item cap.

5. EVIDENCE
Record per dispatch: pipeline and features F1-F6, tier, effort, outcome, cause code (in place of a free-form difficulty), verified flag, tokens and time, rework rounds, and the LEAD tokens spent on the brief and the review. The lead tokens are the hidden cost of the "cheap" low tier. Link later fixes back to the original agentId to count escaped defects per tier.
Metrics:
- first-pass acceptance by tier and task class;
- cause mix;
- p_sample measured directly from Best-of-N rounds: record all N outcomes, and agreement within one brief shows the correlation at no extra cost;
- cost per accepted result, including failed attempts and lead overhead (project 2 AUT-05 already defines this), in tokens weighted by each tier's quota rate.
Testing "failure = lead failure": on a sample of failures (about 1 in 4):
- rerun the identical brief (a pass means the failure was random);
- if that fails, rerun with facts added to the brief (a pass means brief_gap);
- if that fails, give the original brief to the next tier (a pass means capability).
The premise is refuted for a task class if capability exceeds about 25% of its failures.
Sample sizes:
- Estimating p = 0.10 to within 0.05 takes about 140 attempts per cell; telling 10% from 20% takes about 150-200 per group.
- At n=30, 3 failures out of 30 gives a 95% interval of about 4-26%; 0 out of 30 only bounds p below about 10% (rule of three).
- Today there are 13 outcome records in total and no model observations.
Realistic plan:
- Use coarse bands (under 10, 10-30, over 30%) with per-cell Bayesian (Beta) estimates, pooled across similar classes.
- Run paired tasks, the same brief on two tiers; about 30 pairs detect only gaps of around 30 points.
- Collect data from rounds you run anyway. AUT-03 (4 cases x 2 arms, 3 cohorts, "benefit not established") shows that formal trials cost too much for one owner.
- The Harness product forbids calibration tasks for product Roles, so this measurement belongs to the development teams.

6. CUTS
- Merge the three writer roles into one implementer with a tier parameter, and delete the escalation-ladder sentence in profiles/TEAM.md. This also fixes current drift: TEAM.md gives recovery-engineer as Luna/xhigh, senior-engineer as Sol/medium and verifier as Luna/high, while the TOML profiles say Terra/high, Sol/high and Terra/high.
- Merge scout into explorer; an inventory is a style of brief, not a role.
- Drop the 10% rule and the "council" as a mechanism. Use one explorer per independent source, which the existing Research route already does.
- No Best-of-N lanes in project 2, and no pipeline engine in the Harness yet. M2 already fixes Developer -> Reviewer/Tester with 3 rounds, which is P1/P2 without Best-of-N. Pipeline variants need M3-04 (registered Agents), and parallel candidates need the open decision on Runtime workspace ownership (spec item 7, default: serialize). Start with a classifier table in the lead instructions plus telemetry fields. Promote a pipeline to a product graph template only once the data shows it recurs and differs from the others.

OWNER DECISIONS
1. Allow top-tier writing at intake under the three-condition test, or forbid it and accept architect sketch + Luna apply for dense edits in risk areas.
2. The per-item cap (6 proposed) and what happens at the cap: hand the item to you, or finish with a partial result.
3. Latency versus quota preference; this decides when parallel Best-of-N is allowed at all.
4. Whether to spend quota on the sampled rerun protocol, and at what rate.
5. Whether pipelines become Harness product behavior after M3, or stay guidance for the development teams.
6. For risk areas, whether the test author must be a different tier or a different model family.

MISSING EVIDENCE
- No per-tier outcome data. The owner's outcome log has 13 lines (counted only), the model-observations file is empty, and MLflow was not queried.
- Dispatch counts and outcomes of recovery-engineer and senior-engineer in project 2; the state DB was not opened.
- Relative quota cost per tier, and lead tokens per brief.
- Whether low-tier candidates actually differ when resampled with an unchanged prompt; this sets the real value of Best-of-N.
- Not fully read: parallel-writers-design.md (only its rule on disjoint files) and M2_DELIVERY_PLAN.md (searched only).

## Answer 2: gpt-6.2-sol xhigh (verbatim)

Default to one low-tier developer for bounded work and choose the middle tier at intake when implementation requires reasoning across coupled components.  
Keep a top-tier implementer as a manual exception for a bounded change where implementation and discovery must stay with one writer. Retire the failure-count promotion ladder.  
Use Best-of-2 selectively when an independent check can distinguish candidates and the second attempt earns its cost. Treat 10% as a hypothesis to test.  
Keep Agent Harness M2 on its approved Developer -> Reviewer/Tester sequence. Try the workflow variants as lead playbooks in the Codex orchestrator first.

### 1. When a stronger implementer is warranted

Choose Sol or Opus at intake when all three conditions hold:

- The outcome, scope and invariants are settled, and independent checks can verify the result.
- The remaining uncertainty is how several constraints interact during implementation. A read-only advisor can narrow the problem, but a handoff would force the writer to rediscover material facts or split decisions that must stay coherent.
- A wrong result has meaningful recovery cost, and there is a concrete reason to expect top-tier execution to outperform a middle-tier writer with advice. Until there is matched evidence, treat the assignment as a manual pilot.

A restart transition spanning a journal and process ownership is a candidate if implementation must resolve interleavings as they are observed, with fault checks ready to verify the result. If an architect can settle the transition contract first, give the resulting brief to Luna or Terra. A precise brief controls ambiguity. It cannot guarantee that a model will reason correctly about every reachable state. The [current senior-engineer profile](/home/sr/Projects/Workspace/codex-agent-control-plane/profiles/agents/senior-engineer.toml) would need a different dispatch rule.

### 2. When all low-tier attempts fail

- Settle each attempt, then compare the actual diffs and failing checks. Handle quota, transport and unresolved writes through the existing resume and reconciliation paths. Keep same-tier profile switching separate from capability routing. [Orchestrator recovery](/home/sr/Projects/Workspace/codex-agent-control-plane/README.md#automatic-resume-after-a-usage-limit), [M2 delivery plan](/home/sr/Projects/Workspace/agent-harness/docs/M2_DELIVERY_PLAN.md#user-content-m2-r1-integrate-automatic-continuation-wait-and-profile-switch)
- Repair a faulty check or ambiguous brief, return a local defect to its writer, or split at a stable interface. Use one explorer for a missing fact and one focused advisor for a consequential method choice. Seek the owner's decision when desired behavior, permissions or an acceptable tradeoff are open.
- Retire `recovery-engineer` as a distinct retry role. Terra can take a revised assignment when newly established coupling or empirical debugging needs would have justified Terra at intake. As a starting playbook cap, allow one diagnosis pass and one materially changed follow-up after the initial one or two candidates. Stop on unchanged evidence, an unresolved write, budget exhaustion or a failed follow-up. Return the exact result, failures and decision needed. M2 retains its approved maximum of three completed reviews and stops on an unchanged result. [M2 review policy](/home/sr/Projects/Workspace/agent-harness/docs/M2_REVIEWER_WORKFLOW_PROPOSAL.md#accepted-user-decisions)

### 3. Workflow variants

At intake, record affected components, changed shared interfaces, persisted data or external effects, reversibility, and the available acceptance check. Do enough decomposition to expose dependencies and assign ownership. Open discovery when a specific fact is missing.

For Codex, the lead or owner pins the check before dispatch. Reuse an existing check where possible. If a new one is necessary, give a separate writer ownership of named test files before candidates start. The Terra verifier checks the integrated change in a later wave. In M2, the read-only Reviewer/Tester inspects retained evidence and the owner accepts the exact result. [Codex verifier profile](/home/sr/Projects/Workspace/codex-agent-control-plane/profiles/agents/verifier.toml), [M2 workflow](/home/sr/Projects/Workspace/agent-harness/docs/M2_REVIEWER_WORKFLOW_PROPOSAL.md#binding-behavior)

- **Point fix.** One component, stable interfaces, reversible change, direct check. Pin the regression check, assign Luna, then verify and integrate one patch. Default to N=1. Use N=2 only when the check is cheap and avoiding a delayed retry matters. Stop at verified integration or the failure cap.
- **Standard feature.** Stable interfaces and independently checkable slices. Use one explorer if the dependency map is unclear. The lead pins a feature-level check before dispatch, assigns Luna to bounded slices and Terra where implementation must coordinate stable interfaces, then integrates disjoint patches and runs the feature check with the verifier. Default to one candidate per slice. Allow N=2 on one eligible slice. Stop when the integrated feature passes or a shared contract needs a decision.
- **Cross-cutting change.** A changed shared contract, an invariant spanning coupled components, or material data or permission risk. Map dependencies, review the contract with Sol when consequential, pin an end-to-end invariant check, then assign one Terra integration writer or the top-tier exception from answer 1. Use N=1 for implementation. Add a focused independent review of the integrated failure paths. For a migration, require a representative dry run and recovery check before the owner decides on cutover. Stop at accepted evidence or an unresolved invariant or cutover decision.
- **Spike.** A feasible method or discriminating check is missing. The lead states the question, what observation would settle it and a time cap. Start with one Luna explorer or a Terra empirical probe. Allow a second probe only for a distinct hypothesis. Sol advises on a consequential method decision. Review findings against the evidence and carry a chosen method and check into a delivery brief. Stop when the evidence resolves the question or the time cap is reached.

### 4. How to select a candidate

Freeze the brief, baseline, required checks and tie-breaker. Use fresh contexts and isolated worktrees. Keep acceptance checks under separate ownership and score the actual patch with the same checks. Confirm that the check rejects a known bad result where practical. Candidate-authored tests can supplement the gate. Review the diff for fixture-specific shortcuts and out-of-scope changes.

Select only among candidates that pass every mandatory check and scope review. Prefer the smallest maintainable patch that satisfies the contract. Integrate one whole candidate and rerun the checks on the integrated state. The orchestrator's disjoint lanes auto-apply successful patches, so overlapping candidates need separate, unpublished worktrees. Cross-cutting implementation gets one integration owner. If no candidate qualifies, use the diagnosis in answer 2. [Writer admission and worktrees](/home/sr/Projects/Workspace/codex-agent-control-plane/README.md#parallel-writers-in-worktrees)

### 5. What to measure

Let `p` be first-candidate failure and `q` be second-candidate failure conditional on the first failing on the same task. The second candidate rescues `p * (1 - q)` of tasks before grading errors. At `p = 10%`, independence gives a 9-point gain. If `q = 80%`, the gain is 2 points. Compare that gain with the full cost of checking, selecting and integrating. Sequential fallback spends on the second candidate only after failure. Parallel execution buys latency at a higher usage cost.

Use MLflow traces alongside independent verdicts. Record intake class and routing reason before dispatch, actual model and effort, both candidate outcomes, defect reason, post-integration escapes, owner rework time, elapsed time, and total usage per accepted task. Include rejected and abandoned work in the resource totals, distinguish infrastructure failures from implementation failures, and leave unverified outcomes and unmeasured spend unknown. [Metric definitions](/home/sr/Projects/Workspace/codex-agent-control-plane/docs/aut-05-metric-definitions.md)

Start with 20-30 distinct paired tasks across one or two recurring classes. Compare one Luna, Best-of-2 and Terra where eligible. On rare senior cases, compare Sol with Terra plus advice using the same brief and independent checks. Counterbalance order and score blind to tier where practical. This can expose large differences. Even 10 failures in 100 independent tasks puts the 95% interval at roughly 6-17%, with only about ten first failures available to estimate `q`. Expand the policy if verified acceptance or owner time improves at acceptable usage. Drop Best-of-2 if failures cluster or checks miss defects. Expand senior execution only if it repeatedly beats the advisory route on the intake criteria above.

### 6. What to cut

Skip mandatory explorer councils, routine audits, automatic tier promotion, and a configurable workflow engine. Use one brief format, four playbooks, one writer per coherent change and the smallest check that can expose the relevant failure. Keep writer admission, restart reconciliation, spending limits and explicit acceptance. Reuse the M2 runner sequence and revisit workflow machinery after real use reveals a repeated need. [Post-M2 plan](/home/sr/Projects/Workspace/agent-harness/docs/POST_M2_DELIVERY_PLAN.md), [Pipeline ADR](/home/sr/Projects/Workspace/codex-agent-control-plane/docs/adr/phase-c-pipelines-routing.md)

### Owner decisions

- Set the acceptable quota, spend and elapsed-time budget for a second candidate.
- Decide which consequences warrant a top-tier implementation pilot and which require direct owner judgment.
- Decide when repeated use justifies promoting a playbook from the Codex orchestrator into Agent Harness.

### Missing evidence

I had the plans and role definitions. I did not have the owner's outcome dataset or MLflow traces, matched tier comparisons, observed failure correlation, check escape rates, or end-to-end costs for these alternatives. The suggested caps and intake criteria are starting rules for real use.