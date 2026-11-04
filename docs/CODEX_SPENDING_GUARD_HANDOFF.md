# Codex spending guard quota-floor handoff

Status: PARTIAL, UNACCEPTED. Do not merge or claim guard enforcement from this checkpoint.

- Base: develop `c8a027c`. Topic/worktree: `feat/codex-spending-guard`,
  `../agent-harness-worktrees/codex-spending-guard`. Lead owns Git; all agents stopped work.
- Supported read-only developer quota at `2026-11-04T15:29:56Z`: 4 percent five-hour and
  85 percent weekly remaining. No model turn. Contributor floor pauses further development.
- Accepted design: [guard contract](CODEX_SPENDING_GUARD_DESIGN.md). Conservative sparse stops,
  no cached metadata merge, funded profiles refused, no Role activation or live spending claim.
- Draft source: pure `providers/codex/spending.py`, additive quota mapping/billing wrappers,
  adapter pre-thread admission/typed denial and in-turn stop/confirmation/outcome integration.
  These adapter paths are not verified. Existing default behavior is changed by this draft.
- Worker evidence: 16 pure guard tests passed; targeted Ruff and `git diff --check` passed.
  No adapter/in-turn suite, method-order updates, cancellation/approval-race evidence, mypy,
  full suite, build or installed-package acceptance for this source. Do not reuse the prior
  3140-pass suite as evidence for this changed code.
- Source review: INCONCLUSIVE. Reproduced helper bugs: valid empty bucket tables were denied;
  arbitrary reached-type strings were mislabeled exhausted. Fixes exist but final deltas are
  not independently re-reviewed. The 0.166.0 known reached-type enum must remain explicit;
  unknown future values stop without becoming verified quota evidence.

## Resume sequence

1. Obtain a fresh supported quota read above 10 percent; never infer renewal from reset time.
2. Inspect the actual WIP diff and accepted contract. Re-review helper fixes, then finish adapter
   cases and exact added-read method-order expectations. Do not weaken existing assertions.
3. Prove interrupt-before-confirmation under one deadline, first-wins stop cause, late-completion
   latch, raw malformed windows, conservative sparse updates, post-latch journaled approvals,
   repeated cancellation/drain, containment flags and runner not-started/model-turn accounting.
4. Run focused guard/adapter/quota/product-runner checks and locked lint/format/mypy; independent
   source acceptance precedes one frozen full/build/external-installed verification pipeline.
5. Update status/docs and merge only an independently accepted, verified result into develop.

The previous 10-thread live budget is exhausted. No real model turn, account change, credit use,
Role activation or main/remote write is authorized by this handoff. Complete Role authorization
remains separate. Local inspection found named beta permission profiles as a concrete next
filesystem-boundary option, but only configuration acceptance was observed, not runtime safety.

Temporary context, if retained: `/tmp/agent-harness-m2-policy/` contains the decision review,
boundary context and partial source review. The checked-in design and this handoff are durable.
