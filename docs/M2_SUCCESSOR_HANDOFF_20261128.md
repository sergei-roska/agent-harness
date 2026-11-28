# M2 Successor Handoff - 2026-11-28

## Coordination

The active Blackboard run is `agent-harness-m2-u3-reconciliation-20261128`, coordinated by `m2_supervisor_20261128`. The `codex-work` profile uses `/home/sr/codex-work/team-blackboard.sqlite`; `codex-home` defaults to `/home/sr/codex-home/team-blackboard.sqlite`. These are separate databases, so the run is not automatically visible across profiles. Continue from the `codex-work` database or explicitly configure both profiles to the same database.

## Repository state

- Integration baseline: `develop` at `a59652f5e7f4aba5b64a86eff168a4842e2a3909`.
- The current handoff note is on `docs/m2-successor-handoff-20261128` in `/tmp/agent-harness-successor-handoff-20261128`.
- Preserve the pre-existing root-worktree changes: `AGENTS.md`, `README.md`, `docs/LOCAL_OPERATOR.md`, `docs/M2_DELIVERY_PLAN.md`, `docs/MASTER_PLAN.md`, and untracked `.worktrees/`.
- Do not reset, clean, or remove existing worktrees. Do not push, write to remotes, change `main`, or rewrite history.

## Accepted evidence

- `ac14c509`: fake-role regression confirms revoking Reviewer approval after a durable pending handoff prevents a new unauthorized Reviewer Attempt or a cross-Role substitute.
- `5d2fe9d`: cancellation after a lost W2 handoff acknowledgement repairs exact missing Task validation references before terminal projection; four focused cancellation cases passed.
- `025d33f`: installed-wheel fake-owner P3 regression gates unrelated Task dispatch until the full recovery scan completes. The parked UNKNOWN Task is not replayed; the unrelated Task runs once; repeated recovery adds no facts; STOP drains cleanly. The focused and adjacent selector checks passed.
- These are offline fake-provider results. They do not close full P3 acceptance or M2.

## Current live queue and boundaries

The latest read-only Product queue snapshot was observed at `2026-11-28T13:57:54Z` and was non-atomic across the stores: 52 Tasks (33 COMPLETED, 10 WAITING_FOR_APPROVAL, 6 FAILED, 3 CANCELLED), all submissions RECONCILED, and zero queued or unreconciled submissions. No genuine runnable Product Task was available. Do not decide or duplicate the 10 user-owned approval reviews.

No further quota refresh, provider turn, forced quota signal, paid use, login, account mutation, or remote revocation is authorized by the current scope. Resume task-dependent live checks only when a genuine user-originated runnable PRODUCT Task exists and current eligibility and limits permit it. Do not create calibration or evaluation Tasks. Frozen-candidate review and final M2 acceptance belong to the user.

## Open M2 gates

- M2-01: full startup and resumed-run isolation.
- M2-02: live billing guard; paid use is not authorized.
- M2-03: live provider process-tree cancellation and timeout.
- M2-04: full P3 recovery acceptance.
- M2-07: automatic live interruption/quota-wait continuation.
- M2-08: automatic live profile switch after a natural quota-ineligible signal.
- M2-09: remaining W2 request/receipt and integrated STOP, cancellation, and revocation recovery.
- M2-10: full account lifecycle; remote session revocation is unsupported.
- M2-05: frozen-candidate review; M2-06: final user acceptance.

## Next safe task

The next distinct W2 gap is durable Reviewer `RECEIVED` receipt recovery before Attempt/Step projection. In `tests/unit/test_reviewer_workflow_runner.py`, persist a real Reviewer response, interrupt before `_finish_attempt`, then restart over the same stores with no queued fake adapters. Verify the same receipt is reused, exactly one correctly bound report exists, there is no new Reviewer invocation or rework handoff, the Task remains `WAITING_FOR_APPROVAL` without a user decision, and repeated entry is idempotent. Use fake Roles and disposable stores only. Blackboard task: `m2-w2-received-receipt-projection-test-20261128` (planned, unassigned).

The P3 next-gap audit `m2-p3-next-gap-after-multitask-20261128` is also planned and unassigned. No agents remain active; no new assignments were made for this handoff.
