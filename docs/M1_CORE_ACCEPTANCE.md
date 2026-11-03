# M1 core integration acceptance

Status: the integrated M1 core (R restart parking + F1 durable cancellation + A
authoring core + F2 scenario consumption and fixed action policy) is
independently accepted on branch `feat/m1-core-integration`, source `0845d02`
(`1b71080` adds documentation only). This is not M1 milestone acceptance: the
T application API and U UI integration, and the installed-package UI acceptance
in [M1 remaining design](M1_REMAINING_DESIGN.md#acceptance), remain open.

## Composition

- develop `33a062f`
- R: `feat/fixture-restart-parking` `eb014e9` (source `4bc23fd`)
- F1 + A + F2: `feat/fixture-cancellation` `6a62e90`
- Integration seam tests: `tests/unit/test_fixture_core_integration.py`

Both merges were textually clean. The branches changed disjoint source files:
the merged `fixture_restart.py` and `fixture_owner.py` equal R, and the F branch
left them at the e4c4 base. The restart gate classifies originals from retained
execution facts only. A durable cancellation request is a claim, not an
execution fact, so the gate does not read request content; `cancellations.sqlite`
is validated with the fixed Runtime resource set before and after every
assessment.

## Review evidence

- R `914f3ba`: independent review approved every legal publish crash prefix
  (report before Task validation reference included) and confirmed that
  forged/orphan report and missing-Task refusals were preserved. 67 restart tests
  passed.
- R `4bc23fd`: one zero-length store is accepted as UNRESOLVED only when it is
  the last present store in creation order and is not `configuration.sqlite`.
  Independent review confirmed the creation-order precondition and the negative
  shapes. 87 restart tests passed.
- Integrated core `0845d02`: independent review approved the merge semantics:
  adapter cancellation closes and settles, cancel-then-crash parks, F2 FAILED
  closures settle, and no UNSAFE_ACTION path exists without the fixed authorizer.

## Verification

- Locked sync, Ruff lint and format, and mypy (132 files) passed.
- Frozen full suite on `0845d02`: 1883 passed in 700.28 s.
- Wheel and sdist built (`agent_harness-0.1.0.dev0`; wheel sha256
  `50452d88faa581f4839860ae1cb86e2bfe4a233171ae08a5f04dc6e5c3f26058`).
- Source-external installed-package acceptance: a fresh venv (Python 3.13.12)
  with locked runtime dependencies and the wheel, run with `python -I`, an empty
  environment and no repository path on `sys.path`. Child owners ran as
  `python -I -m agent_harness.runtime.fixture_owner`. Each criterion used a fresh
  Runtime root:
  - Whole path (e4d): PASS. Submit, dispatch and closure; result bytes verified,
    evaluation report decoded; STOP/START reached generation 2 with every store
    row digest unchanged.
  - R, owner SIGKILL while idle with retained history: PASS. Generation 2, old
    facts identical, new Task closed.
  - R, owner SIGKILL while a HOLD Task was DISPATCHED without receipt: PASS.
    Original parked UNRESOLVED, not re-invoked after the HOLD timer, new Task
    closed in generation 2.
  - R, zero-length trailing store (in-child crash hook copied from the restart
    tests): PASS.
  - Cancellation: PASS. Queued (no intent minted), in-flight HOLD (CANCELLED
    receipt at the adapter boundary), after finish (Task stays COMPLETED), and
    cancel-then-crash (parked, request unchanged). Outcomes were derived from
    durable facts by the harness, because the status API belongs to slice T.
  - Policy: PASS. SUCCESS, PROVIDER_AUTH_ERROR, UNSAFE_ACTION (external write
    refused, effects NONE) and HOLD, also in generation 2 after a restart.

## Limitations

- A crash during a store's initialization COMMIT (a non-empty file with a hot
  journal) refuses START until an operator resolves it.
- A real race SIGKILL immediately after a cancellation request was not run; its
  outcome is non-deterministic. The deterministic in-child hooks cover the
  windows.
- Interrupted work is parked and never resumed in M1 (see the known
  limitations in [M1 remaining design](M1_REMAINING_DESIGN.md)).
- The harness reuses provisioning and crash-hook logic copied from tests. It was
  run from temporary storage and is not part of the repository.
