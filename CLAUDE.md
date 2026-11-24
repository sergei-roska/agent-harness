# Claude Code instructions

Read [AGENTS.md](AGENTS.md), README.md and the other documents it lists. AGENTS.md is written for Codex, so
its Astra/Codex-profile rules do not apply to Claude Code. The section below applies to every agent.

## Relaxed working rules (owner decision 2026-11-24)

This is the owner's personal project. It is not a client deliverable and does not go to production as a
service. These rules relax the strict defaults elsewhere in this file and in the planning documents.
Where they conflict, this section wins. They govern contributor behavior only, not product behavior.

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
  only before the owner asks for a release or when a change is broad. Report what was run; a skipped
  broader check is noted, not a blocker.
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
