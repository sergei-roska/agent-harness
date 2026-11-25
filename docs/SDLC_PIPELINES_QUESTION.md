# Design question: escalation, Best-of-N, and SDLC pipeline variants for an agent harness

You are asked for an independent design opinion. Do not edit any files. Answer in English, at most about 120 lines, conclusion first. Disagree with the owner's premises where the evidence warrants it, and say what evidence would change your mind. Do not write any concrete CLI version numbers.

## Context

Two related projects of one owner (single local user, personal tools, not client deliverables):

1. Agent Harness, `/home/sr/Projects/Workspace/agent-harness`. Provider-neutral. A Role defines behavior and permissions, an Agent is Role + provider profile/model, a Profile is an account. Milestone M2 has two Roles (Developer, Reviewer/Tester), quota-aware automatic profile switching on the same model tier, a Spending Guard, restart recovery. Read-only references: `docs/MASTER_PLAN.md` (sections 1-10), `docs/M2_REVIEWER_WORKFLOW_PROPOSAL.md`, `docs/POST_M2_DELIVERY_PLAN.md`, `docs/M2_DELIVERY_PLAN.md`.
2. Codex Universal A2A Orchestrator, `/home/sr/Projects/Workspace/codex-agent-control-plane`. A lead (coordinator) plus specialist roles on a Codex model ladder (lowest tier "Luna", middle tier "Terra", top tier "Sol"). Read-only references: `README.md` (sections Roles, Writer admission, Parallel writers in worktrees, Automatic resume, Acceptance), `profiles/agents/*.toml`, `docs/`. NEVER open `.env`, `.aws`, `.runtime`, or any credential or auth file.

Roles in project 2 today: coordinator (lead, read-only), explorer and scout (read-only mapping/inventory, low-mid tier), engineer (workspace-write, low tier), recovery-engineer (workspace-write, middle tier: "retry a harder bounded implementation after a concrete first low-tier failure"), senior-engineer (workspace-write, top tier: "escalated bounded implementation when low-tier attempts remain unable to complete correctly"), verifier (QA, writes only test files named in the brief, runs in a later wave than the implementation), auditor (read-only, selective audit with a concrete trigger), architect (read-only second opinion on one decision, top tier, xhigh).

The owner uses the same idea with Claude-family models in a separate team (Haiku = low tier, Sonnet = middle tier, Opus = top tier): Haiku is the default executor, Opus is used for design and review.

## Owner's positions (their reasoning, paraphrased)

- A low-tier model (Luna, Haiku class) can execute ANY well-specified task given enough context. A failure of such a model is formally a failure of the lead (an under-specified brief or a bad decomposition), not proof that the model is too weak.
- When an independent, discriminating test can be written, and the per-attempt failure probability of the low-tier model reaches about 10 percent, running several low-tier candidates (Best-of-N) and selecting the passing/best one is acceptable and cheap.
- A middle-tier model (Terra, Sonnet class) is chosen UP FRONT, at assignment time, when it is clear from the start that the implementation must account for interactions among a set of components, which the low tier cannot handle by nature. It is not a retry.
- Escalation of developers to stronger models after failed attempts should be abandoned. The existing recovery-engineer is "a lead error plus a number of failed attempts, then a stronger model". The owner asks: when is senior-engineer ever needed, and what uncertainty justifies it?
- The lead should decompose every task on intake. Under uncertainty it should convene a council of explorers to gather information. If, after that, the open question is the METHOD of doing the task, the owner's answer is to call several low-tier models to probe or enumerate variants, or run Best-of-N, then choose the best solution.
- New idea: the harness needs an SDLC-like layer with different pipeline/workflow variants, because tasks differ: simple, complex, global (cross-cutting), pointwise.

## Questions

1. Is there any legitimate case for a stronger-model IMPLEMENTER (the senior-engineer role) at all? State the precise conditions, or argue the role should disappear and stronger models should act only as read-only advisors/designers (for example architect, auditor) while low and middle tier implement. Give decision criteria a lead can evaluate at intake, not after failure.
2. Define the protocol for the case where N low-tier attempts fail. Is recovery-engineer ever warranted? What does the lead do instead (diagnose the brief, re-decompose, explore, consult an advisor, hand to the owner)? Define stop conditions so the loop cannot run unbounded.
3. Propose a SMALL set of pipeline variants (for example: point fix, standard feature, cross-cutting/global change, spike/research, migration; choose and justify your own set). For each: stages, roles, model tiers, who writes the discriminating test and WHEN (before candidates?), whether Best-of-N or variant probing applies and with what N, review points, integration of independently produced solutions, and stop conditions. Also propose how the lead classifies a task into a pipeline using measurable criteria (for example number of components touched, whether interfaces are already specified, whether a discriminating test exists, blast radius).
4. Best-of-N correctness: correlated failures from a bad brief, tests that can be gamed, how to keep the discriminating check independent of the candidates, how to integrate or select among candidates, merge conflicts for global changes, cost blow-up. What is the right selection rule?
5. Evidence: the owner records per-subagent outcomes (accepted, reworked, rejected, abandoned; task type; difficulty; model; effort; verified or not; reason codes) and exports traces (requests, tool calls, durations) to MLflow. What measurements would validate or refute the 10 percent threshold and the tier-selection criteria, and what sample sizes are realistic for a single owner?
6. What would you cut or simplify? The owner's rules for these tools: single local owner, simplest design that works, no protocol hardening for threats that do not apply, fewer larger coherent changes, minimal tests.

## Return format

Conclusion in 3 to 5 lines; then answers 1 to 6, each short; then a short list of the decisions the owner must make themselves, and what evidence you did not have.
