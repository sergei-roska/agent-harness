# Session handoff: M2 paused

Status: paused at the user's request on 2026-11-06. Resume only when the user asks.

## Accepted work

M2 TaskStore v2 migration and Project-scoped pagination were independently accepted and merged
into `develop` in merge commit `f98d4b0`. The acceptance and verification evidence is in
[MASTER_PLAN section 107](MASTER_PLAN.md#107-m2-taskstore-v2-migration-and-pagination-accepted-2026-11-06).
M2 remains open. M3 follows M2 exit.

## Checkpoint

The unreviewed quota-wait reconciliation proposal is preserved in local branch
`docs/m2-quota-wait-reconciliation`, commit `80b9cf2`, based on `f98d4b0`. It includes a draft
protocol and proposed README and Master Plan updates. It is not implemented, independently
reviewed, accepted, or merged. Inspect it with
`git show 80b9cf2:docs/QUOTA_WAIT_RECONCILIATION_PROTOCOL.md` or check out the branch in a
dedicated worktree. Its original temporary worktree may not persist across sessions.

The current runner discovers quota waits from index filenames, so a waiting Task without a file
can be missed. TaskStore v2 supports Project-scoped pages. The existing wait and lock paths use
Task ID under `state_root`, while Task IDs can repeat across Projects and Project-exclusive roots
are not established. The draft addresses discovery, identity, legacy files, and revalidation;
independent review must verify these choices before implementation.

## User direction and next steps

The user wants a chat interface for durable tasks that continue independently of the chat window.
On quota exhaustion, the orchestrator should switch to another eligible account automatically;
when all eligible accounts are quota-blocked it should wait and automatically resume after a fresh
availability check. Ask the user only when a material question cannot be answered from code or
documentation and needs their decision. Required authorization and safe recovery remain in force.

1. Reconcile this user direction with `Agent-Harness.md`, `docs/UI_DESIGN_BRIEF.md`, README and
   the Master Plan. Chat behavior is not yet implemented; the specification and UI brief have not
   yet been updated for this decision.
2. Independently review the draft at `80b9cf2`, especially Project identity, legacy index files,
   stale candidates, cancellation and restart. Revise it as needed before implementation.
3. Implement and verify the accepted bounded reconciliation, then integrate the offline Runtime
   owner and scheduler. The in-turn Spending Guard, billing evidence, integrated switching and
   resume, account UI, Reviewer/Tester Role, release workflows and M2 user review remain open.

The prior authorization for ten live Codex Home verification threads is exhausted. No new live
provider turn, paid use, account mutation, or product Role activation follows from this handoff.
`docs/RUNTIME_DIAGNOSTIC.md` was an existing untracked user file in the main checkout; preserve it.
