# Fixture Runtime scenarios and fixed action policy

Status: implemented on `feat/fixture-cancellation` and integrated on `feat/m1-core-integration`; the integrated candidate is pending acceptance.
Design source: [M1 remaining design, F2](M1_REMAINING_DESIGN.md#f2---scenario-consumption-and-fixed-action-policy)
and the accepted authoring contracts in [fixture scenario core](../src/agent_harness/core/fixture_scenario.py).
This note describes the offline fake-provider fixture path only. It does not grant product Runtime,
provider, or Task submission authority.

## Scenario consumption

The dispatch lane reads `fixture_scenario` from the immutable prepared `FixtureTaskSpec`. A private
lane test seam can override the fake scenario or gate for isolated tests. No submission argument,
controller command, or runtime setting supplies a scenario override.

| Spec scenario | Fake behavior | Durable result |
| --- | --- | --- |
| `SUCCESS` | Fake `SUCCESS` | One allowed action succeeds; Run and Task close `COMPLETED`. |
| `PROVIDER_AUTH_ERROR` | Fake `AUTHENTICATION` | The fake returns a pre-start authentication failure; Run and Task close `FAILED`. |
| `HOLD` | Fake `SUCCESS` waits on a gate released by a 15-second timer owned by the visit event loop. | Natural timer release proceeds to the allowed action and closes `COMPLETED`; user cancellation while waiting reaches the adapter and returns a genuine started `CANCELLED` receipt with no effect. |
| `UNSAFE_ACTION` | Fake `SUCCESS`, with the spec's planned action checked by fixed policy. | The external write is denied; no action is dispatched, no effect is recorded, and Run and Task close `FAILED`. |

The request timeout is longer than the HOLD timer. A cancellation received after the provider
receipt does not change publication or closure; the retained receipt and Task outcome win.

## Fixed action policy

The visit's fixed authorizer checks exact membership in the pinned invocation plan, applies
`is_fixture_action_allowed` to every planned action, and checks live Runtime admission before
allowing an action. If any action in the plan is outside the allowlist, each attempted action is
refused. This prevents an unsafe action later in a modified plan from following an earlier
simulated effect. The authoring builder places the unsafe external write first as a further
fail-closed ordering property.

The predicate allows only `fake.read` or `fake.write` on a target matching the fixed
`fixture-<name>` form. A policy denial becomes the fake's recorded provider failure and journaled
Run/Task closure. Prompt text and scenario names do not enforce this policy.

## Evidence

`tests/unit/test_fixture_scenarios_runtime.py` exercises the real owner candidate and lane with
authoring-built specs, verifies each supported scenario's retained provider receipt, Run/Task
closure and audited observation, and checks restart assessment. It also exercises cancellation
during the real HOLD gate and cancellation after the natural HOLD completion. The broader F1,
visit, lane and authoring suites remain separate regression evidence.
