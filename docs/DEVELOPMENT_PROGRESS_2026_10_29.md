# M1 development progress and quota handoff

Recorded at 2026-10-29T15:34:42Z. The supported read-only Codex CLI
`account/rateLimits/read` for `/home/sr/codex-home` reported 4 percent
five-hour and 8 percent weekly remaining (300/10080-minute windows), without
starting a model turn. The user explicitly requested preservation of work.
The AGENTS quota rule applies: no new development task, batch or assignment;
finish or checkpoint active work, record checks, then pause. Resume new work
only after a fresh supported reading above 10 percent or a user policy change.

M1 is NOT complete. Only the accepted UI shell, installed single-generation
fixture dispatch and prior design decisions are integrated in develop.
No unaccepted source below was merged into develop. No main promotion,
remote push, live provider, paid API or real account mutation occurred.

## Durable checkpoints

All paths are under `../agent-harness-worktrees/`. Lead owns Git. Workers have
finished their current turns; no further source edits or checks are authorized
under the current quota observation.

| Slice | Branch / worktree | Checkpoint | State |
| --- | --- | --- | --- |
| R + e4c4 fixes | `feat/fixture-restart-parking` / `fixture-restart-parking` | `914f3ba` | Latest narrow correction awaits independent re-review; no final acceptance |
| F1 + A + F2 | `feat/fixture-cancellation` / `fixture-cancellation` | `6a62e90` | Source gates passed; combined final Runtime acceptance pending |
| A ASCII repair | `feat/fixture-authoring` / `fixture-authoring` | `f064e75` | Reviewed; full test AST preserved; never merge A without F2 |
| T API | `feat/fixture-transport` / `fixture-transport` | `ee8d4c3` | Existing-only read/security source gate passed at `b643ce3`; newest cancellation/scenario wiring awaits review |
| U UI integration | `feat/m1-ui-integration` / `m1-ui-integration` | `9ceb4d3` | Initial review REJECTED; five concrete corrections remain |

## Verified progress and limitations

- R: the old fixed two-second recovery budget is replaced by the START
  deadline. A real ten-original dead-RUNNING-owner regression durably reached
  generation 2 with unchanged old facts. An earlier focused run passed 245
  tests and locked tools. Subsequent review found missing-Task validation and
  forged/orphan report bugs; those are fixed. A later review found a valid
  crash prefix incorrectly rejected: Run report publication before the Task
  validation reference. Checkpoint `914f3ba` now accepts that prefix using the
  current result-only Task, or its preceding revision once the reference is
  committed. Four latest targeted tests passed, prior corrupt-store/report
  probes retain their expected results, Ruff/diff checks passed. The broader
  restart-file run was interrupted after 26 tests and is NOT a passing run;
  mypy was not repeated after the last narrow delta. Independent re-review,
  final combined focused/full/build/installed recovery evidence remain open.
- R technical boundary: missing/zero Task permits only other provably empty
  valid business stores; all present facts must match the spec. BUSY is an
  audited non-fact claim only. Complete verified results and exact report
  derivation are required. See the accepted remaining design and amended
  restart protocol; do not revive the rejected header-only or report-only
  shortcuts. Interrupted consistent old Tasks are parked UNRESOLVED and never
  re-executed, as the user explicitly selected.
- A: independent authoring/submission checks passed 135 tests. The only
  blocker was literal Unicode in two tests; escaped repair preserves the
  complete module AST and passed the targeted test. Initial source approval
  retains the mandatory A/F2 joint integration gate.
- F1: worker focused checks passed 275 tests; independent focused checks
  passed 162. Durable immutable cancellation, pre-intent skip, adapter-only
  user cancellation, race-safe latch and unchanged STOP passed source review.
- F2: worker scenario checks passed 5 tests plus 235 regression checks;
  independent scenario checks passed 5. An external installed-child harness
  matched 47 runtime pins and exercised all scenarios, genuine cancellation,
  closure/audit, STOP/restart and settled-fact preservation. That harness did
  NOT run R crash recovery and must run again against the final R integration.
- T: initial 122 API/status/launcher checks and mypy passed. Review found GET
  catalog/Task provisioning and a foreign-root symlink leak. Corrected
  existing-only preparation/locking plus pinned-resource checks passed
  255 related checks, targeted regressions and independent probes. Namespace
  identity checks are checkpointed, not strong same-UID race containment.
  Latest `ee8d4c3` additionally provisions the required cancellation DB only at
  explicit startup, wires the real F1 facade and exposes supported F2 scenarios
  only for an explicit fixture root. Its focused suite passed 128 tests and
  integration selections passed 16; mypy (138 files), Ruff/format/diff/ASCII
  passed. This latest integration has NOT been independently reviewed or run
  through a final full suite.
- U: API-backed UI code is committed, but only four shell tests and scratch
  route-mocked browser checks passed. No configured Runtime was started for
  those checks; mocks are not milestone evidence. Independent review found:
  restored drafts lose their original base revision; unverified artifacts
  appear verified; Runtime polls overlap and failures retain stale controls;
  late cancellation responses cross Project/Task context; unavailable
  cancellation stays enabled. Fix these before real installed UI acceptance.

## Next actions, in order

1. Revalidate current quota, branches/status and this handoff. Do not restart
   a process merely because old observation output is missing; inspect actual
   handles. There was no passing full-suite run for these final candidates.
2. Independently re-review the latest R report-publication correction and
   legal crash-prefix coverage, preserving the existing negative probes.
3. Combine reviewed R with F1/A/F2 in a topic integration checkout. Verify
   actual final interfaces and provisioning, then one frozen full suite,
   tools/build and source-external installed Runtime/recovery acceptance with
   separate criteria for R, cancellation, policy and e4d. Never merge A alone.
4. Review T's actual cancellation/scenario wiring against the integrated core;
   retain the existing-only read/security guarantees. Merge the corrected R
   source into T before final recovery tests.
5. Fix the five U findings in the same UI topic, re-review, then integrate the
   real reviewed API/core. Demonstrate both themes with actual installed
   Project configuration/preview, submission/results, queued/in-flight cancel,
   STOP/START, crash recovery with unresolved parking, Project isolation and
   unsafe-action refusal. Only then audit and accept the full M1 milestone.

## Supporting temporary evidence

These paths are supplemental. The commits and facts above are the durable
handoff; temporary artifacts may disappear.

- `/tmp/agent-harness-m1-resume-20261029/review-authoring-a-1.md`
- `/tmp/agent-harness-m1-resume-20261029/review-cancellation-f1-1.md`
- `/tmp/agent-harness-m1-resume-20261029/review-scenarios-f2-1.md`
- `/tmp/agent-harness-m1-resume-20261029/review-restart-r-1.md` and `review-restart-r-2.md`
- `/tmp/agent-harness-m1-resume-20261029/review-transport-t-1.md` and `review-transport-t-2.md`
- `/tmp/agent-harness-m1-resume-20261029/review-ui-u-1.md`
- `/tmp/agent-harness-m1-resume-20261029/runtime-acceptance/handoff.txt`
- `/tmp/agent-harness-m1-resume-20261029/transport-integration-api-status-launcher.txt`
- `/tmp/agent-harness-m1-resume-20261029/transport-integration-focused-cases.txt`
