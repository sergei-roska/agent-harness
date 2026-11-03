# Fixture authoring core

Status: implemented on branch `feat/fixture-authoring` (baseline `develop`
`e41a2dd`), pending independent review. This is slice A of the
[M1 remaining design](M1_REMAINING_DESIGN.md) section "A - fixture authoring
core". It is source-side, test-only and offline: it builds data and grants
nothing. No Runtime, store, lane, HTTP or control-plane change is part of it.

## What exists

Modules under `src/agent_harness/core/`, none exported from the package
`__init__`. Every public function requires the keyword `fixture_test_only=True`
(strict boolean, otherwise `ValueError`).

- `fixture_scenario.py`: `FixtureScenario` (`SUCCESS`, `HOLD`, `UNSAFE_ACTION`,
  `PROVIDER_AUTH_ERROR`), `FIXTURE_HOLD_SECONDS = 15`,
  `FIXTURE_REQUEST_TIMEOUT_SECONDS = 60`, and the fixed action predicate
  `is_fixture_action_allowed(operation, target, *, fixture_test_only)`. The
  allowlist is the operations `fake.read` and `fake.write` on targets named
  `fixture-<name>`; this covers every planned action of the existing accepted
  test specs (`fake.write` on `fixture-counter`). `FIXTURE_ACTION_DENIED_REASON`
  is the fixed reason for a later enforcing authorizer.
- `fixture_catalog.py`: one Harness-owned global bundle, Role, Agent and
  AccountProfile for the offline fake provider (test-only names and texts, no
  credential), `build_fixture_snapshot(project, snapshot_id=, created_at=,
  fixture_test_only=)` and the typed refusal `FixtureAuthoringUnsupported`.
  A Project must enable exactly the fixture Role and Agent and no plugin, MCP
  server or skill.
- `fixture_preview.py`: `build_effective_context_preview(project, task_goal=,
  task_constraints=, fixture_test_only=)` returns a frozen
  `FixtureContextPreview` with the seven specification layers in order (fixed
  policy, global, Role base, Project, Project-Role, Agent, Task), each with
  source, revision and text, empty layers marked empty. It states that
  concatenation order is not precedence, that only the fixed policy layer is
  machine-enforced, and carries no credential reference. Its `preflight` holds
  five PASS/FAIL checks with reasons: reference validation, fixture Role/Agent
  enabled and bound, provider is the offline fake, required capabilities
  supported, unsupported catalogs absent. The Agent layer shows the Project
  override when present, otherwise the Agent's own instructions.
- `fixture_spec_builder.py`: `build_fixture_task_spec(project, snapshot, *,
  task_id, run_id, goal, scenario="SUCCESS", constraints=(), timestamp,
  fixture_test_only)` builds a `FixtureTaskSpec` with one Step, one Attempt, one
  planned allowed action (`fake.write` on `fixture-counter`), one ASCII result
  derived from the goal, an evaluation plan expecting exactly it, the report
  artifact and timestamps. The provider request instructions are the preview's
  assembled layers; its timeout (60 s) exceeds the HOLD duration (15 s).
  `UNSAFE_ACTION` plans one more action, an `external.write` on a non-artifact
  target, placed first so a runtime denial precedes any simulated effect. The
  builder refuses a failing preflight, a snapshot that is not the catalog
  snapshot of the given Project, and a timestamp too close to the snapshot.
  `timestamp` is the latest instant (`report_created_at`); the other times
  precede it by whole seconds, so the spec passes the e3a future-time check.

## Scenario field and byte-identical default

`FixtureTaskSpec.fixture_scenario` defaults to `SUCCESS` and is declared with
`Field(exclude_if=...)`, so it is omitted from `model_dump`, `model_dump_json`,
the canonical `spec_json` and the digest whenever it equals the default.
Existing specs, retained originals and digests are unchanged; a non-default
value is serialized and changes the digest. An explicit `"SUCCESS"` in a
submitted `spec_json` is non-canonical and the e3a facade refuses it.

## Limits

- The scenario is data only. The lane and visit still run the fixed `SUCCESS`
  fake scenario and the fixed visit authorizer still allows any planned action;
  consumption of the scenario and enforcement of the predicate belong to the
  later F2 slice. The preview text describes the fixed policy, which is not
  enforced in the owner path until then.
- One Step, one Attempt, one output; no product Role, live provider or
  credential.
- The preview is built from a Project revision; it is not stored or versioned.

## Evidence

`tests/unit/test_fixture_authoring.py`: default serialization pinned to the
digests, canonical size and plain-JSON hash captured from `develop` before the
field existed; strict opt-in on every entry point; catalog and snapshot;
preview layers, overrides, disclaimers, no credential, preflight PASS/FAIL with
reasons; predicate table and acceptance of the existing test builder's actions;
builder determinism, ASCII output, per-scenario differences, refusals, Project
isolation; end to end `FixtureSubmissionService.submit` against a real
`SQLiteConfigurationStore`; a built `SUCCESS` spec closing `COMPLETED` with a
`PASSED` evaluation through `run_fixture_task`; a built `UNSAFE_ACTION` spec
closing `FAILED` with no simulated effect when the runner's authorizer applies
the predicate.
