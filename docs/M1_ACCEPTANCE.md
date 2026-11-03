# M1 milestone acceptance

Status: M1, the offline fake-provider end-to-end milestone, is accepted on
2026-11-03. Branch `feat/m1-integration`, code `132b421`. The independent
milestone audit returned ACCEPT on `bfbd150` (code `132b421`). The user
reviewed the integrated UI live and accepted it on 2026-11-03.

Scope boundary: M1 is fixture-only and offline. It uses a test-only fake
provider, fixed fake scenarios and a fixture Runtime. It has no product Role, no
live provider, no paid API, no product Runtime and no account mutation. Nothing
here is promoted to `main`.

## Composition

- Accepted core: R restart parking, F1 durable cancellation, A authoring core
  and F2 scenarios with the fixed action policy. See
  [M1 core acceptance](M1_CORE_ACCEPTANCE.md); the core is merged into develop
  as `428e5f1`.
- T: the protected loopback [fixture application API](FIXTURE_APPLICATION_API.md).
- U: the Project/Task/Runtime [UI integration](UI_INTEGRATION.md) on the
  user-accepted visual basis ([UI review prototype](ui-review/README.md)).

## Acceptance criteria and evidence

Criteria: [M1 remaining design](M1_REMAINING_DESIGN.md#acceptance). The final
evidence is an installed-package UI run in a real headless Chromium. It used the
real API served from the wheel built at `132b421` (sha256
`f0b1a8164e428f22d91a0abd465c277bff5589e4b5acf52448d8b2b20dea6bc0`, rebuilt
identically from `git archive 132b421`) and real child fixture owner
processes. The package was imported from venv site-packages, with no repository
path on `sys.path`. All 11 criteria passed:

1. Project configuration, a seven-layer context preview with preflight, and a
   stale-revision save refused with reload offered.
2. Submission and inspection: byte-verified result and verified evaluation
   report.
3. Queued cancellation: NOT_DISPATCHED, never executed.
4. In-flight (HOLD) cancellation: CANCELLED at the adapter boundary, effects
   NONE.
5. STOP/START with retained history: old facts unchanged, new work in
   generation 2.
6. Owner SIGKILL while idle: the UI shows OWNER LOST; START from the UI
   recovers to generation 2.
7. Owner SIGKILL while a HOLD Task is executing: the Task is shown UNRESOLVED
   and never re-executed; START from the UI recovers and new Tasks execute.
8. Project isolation: disjoint lists; cross-Project detail and cancel refused.
9. UNSAFE_ACTION refusal: FAILED, external write refused, effects NONE, cause
   shown in the UI. PROVIDER_AUTH_ERROR: FAILED, AUTHENTICATION.
10. Both themes, visible keyboard focus on every screen, narrow navigation, and
    clear disabled states for every button variant.
11. Honest failure states: unknown Runtime and stale Task rows, with
    state-dependent controls disabled.

Supporting verification on `132b421`: locked sync, Ruff lint and format, mypy
(143 files), `node --check`, and a frozen full suite of 2084 tests passed; wheel
and sdist were built. Independent reviews covered R, the integrated core, the
UI fixes, the T wiring (including one rejected and corrected post-commit 503
defect), the DEFECT-1 owner-loss projection and the milestone audit (one
rejected and corrected disabled-button defect).

The evidence (screenshots, driver scripts, per-criterion results, logs, the
core installed harness and the review reports) is kept outside the repository
at `/home/sr/Projects/Workspace/agent-harness-evidence/m1-2026-11-03/`. The
final run is in `ui-acceptance-3/`.

## Known limitations

- Interrupted work is parked UNRESOLVED and never resumed in M1. See the known
  limitations in the [M1 remaining design](M1_REMAINING_DESIGN.md) and in
  [M1 core acceptance](M1_CORE_ACCEPTANCE.md).
- While an owner is active, a queued-cancelled Task reads `QUEUED` with
  cancellation `REQUESTED` (unverified), because the owner writes no durable
  skip fact.
- A Runtime START/STOP can answer 503 after the command was registered; read
  `/runtime` for the durable outcome.
- A RUNNING owner whose process observation stays UNKNOWN cannot be stopped from
  the UI.
- `error_message` in Task failure causes is cut to 256 bytes and escaped, but
  carries no truncation flag, and the cut and escaping are untested. Real
  provider text will need path and secret redaction before any live provider.
- An outage shows the raw browser text "Failed to fetch".
