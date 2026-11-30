# M2-S1 live-admission evidence inventory

Date: 2026-11-08. Status: evidence inventory only; M2-S1 and live admission remain
open. This document's original scope did not authorize Codex startup, a provider
Task, account mutation, paid use, or a model turn. Evidence from the 2026-11-04 live
record is historical and belongs to the earlier adapter/configuration path; it is not
current live acceptance of the hardened path.

Update 2026-11-28, superseded on 2026-11-30: the matrix below remains a historical
snapshot. Later evidence does not close S1. Current M2 live-test authorization and
limits are recorded under Current boundary.

## Evidence matrix

| Boundary | Offline evidence | Historical live evidence (2026-11-04) | Current gap and status |
|---|---|---|---|
| Exact CLI and version | No version pin (owner decision, [section 368](MASTER_PLAN.md#368-m2-remove-the-codex-cli-version-pin-2026-11-25)): composition takes the owner-configured absolute binary path, resolved once to its real file; the adapter observes the `initialize.userAgent` version and records it without comparing it. See [runner.py](../src/agent_harness/providers/codex/runner.py) and [adapter.py](../src/agent_harness/providers/codex/adapter.py). | Historical: an earlier live record observed one CLI release; see [live record](research/CODEX_LIVE_VERIFICATION.md) and its version verdict. | Owner-authorized live Product Tasks and one direct adapter turn used the current path ([MASTER_PLAN sections 371-377 and 389](MASTER_PLAN.md#371-first-live-developer-task-on-the-product-path-2026-11-25)), but the current adapter's `initialize.userAgent` value is not recorded. Do not pin or infer a version from those runs. |
| Mediated controls | Developer v1 has offline-reviewed file/command broker, durable bindings, fixed tools and adapter routing. See [handoff](DEVELOPER_CONTROL_HANDOFF.md#L8) and [section 106](MASTER_PLAN.md#L1253). This evidence uses fake transport; it does not prove native CLI or OS boundaries. | The earlier adapter completed one native approval deny/allow round trip inside the disposable repository. The `/tmp` write bypassed approval and succeeded. See [approval record](research/CODEX_LIVE_VERIFICATION.md#L140). | Sections 371-377 record current-path live Developer and Reviewer/Tester mediated file and command tools. Native provider approval paths, approved unsandboxed commands, and subprocess/system bus bypasses remain unverified. The earlier native approval run did not exercise the current fixed mediated Developer protocol. |
| Native configuration and instruction suppression | Generated profile homes, strict config, environment allowlist, integrity checks, and pure layer validation are covered offline. The adapter checks the account first, then calls `validate_config_read_layers` after `initialize` and before quota/thread work. See [profile-home config](CODEX_PROFILE_HOME.md#L91), [validator](../src/agent_harness/providers/codex/profile_home.py#L382), and [adapter call](../src/agent_harness/providers/codex/adapter.py#L1007). | The earlier path observed empty native instruction sources and only the generated user plus empty system config layers. It also observed bundled system skills reaching model context. See [instruction verdict](research/CODEX_LIVE_VERIFICATION.md#L50) and [skills verdict](research/CODEX_LIVE_VERIFICATION.md#L68). | Sections 371-377 and 389 record later authorized current-path use; section 389 observed the expected config layers and child environment for one turn. This does not establish complete startup-source isolation, `skills/list` suppression, or the boundary across every live Task and resume. Native isolation remains UNKNOWN in the provider capability declaration. |
| Authentication and secret storage | Launch environment is built from scratch and omits API/token variables; `.env` is refused. S1a checks present `auth.json` metadata without reading bytes and rechecks its pinned identity before adapter/quota process launch. The accepted offline S1b gate rejects non-null profile `credential_ref` values before Codex Task or quota provider activity; it does not resolve the reference. See [profile layout](CODEX_PROFILE_HOME.md#credential-lifecycle-status) and [credential protocol](CODEX_SECRET_PROVISIONING_PROTOCOL.md#current-upstream-documentation-check). The official [Codex authentication docs](https://developers.openai.com/codex/auth), checked 2026-11-09, describe file storage under `CODEX_HOME` and `codex login status` as reporting the active method; they do not document that status command as a remote authentication or billing check. | The 2026-11-04 account was already logged in to the `codex-home` Harness profile; no login, account switch or credential provisioning was tested. See [authorization scope](research/CODEX_LIVE_VERIFICATION.md#L3). | Metadata checks and reference refusal do not prove authentication or implement absent/unverified/quarantined eligibility gates. There is no product-accepted secret-reference/provisioning lifecycle. The [proposed credential protocol](CODEX_SECRET_PROVISIONING_PROTOCOL.md) passed independent draft review but grants no credential use. API-key environment override behavior, keyring behavior, token rotation/revocation, and other startup credential sources remain unverified. Existing file-backed auth is not a supported provisioning contract. |
| Billing classification and in-turn guard | Offline quota classification fails closed for METERED/UNKNOWN. The subscription-only guard checks the same client's fresh raw billing and availability data before a turn, rejects unsafe in-turn notifications, and keeps its stop latched through interrupt and cleanup; fake-based tests cover these paths. See [quota rules](CODEX_QUOTA.md#L64), [guard](../src/agent_harness/providers/codex/quota.py#L520), [adapter preflight](../src/agent_harness/providers/codex/adapter.py#L851), and [offline acceptance](MASTER_PLAN.md#127-m2-offline-codex-subscription-turn-guard-implemented-and-accepted-2026-11-07). Capability `billing.metered_controls` remains UNKNOWN. Paid-credit opt-in/enforcement is not implemented. | The record observed a plus plan with no credits and no reached-type signal; it did not trigger exhaustion or billing changes. See [quota record](research/CODEX_LIVE_VERIFICATION.md#L38) and [signal limits](research/CODEX_LIVE_VERIFICATION.md#L191). | Live records include SUBSCRIPTION_INCLUDED runs and a METERED/credit-bearing `codex-work` profile that was quarantined (MASTER_PLAN sections 371-377, 389, and 396). They did not exercise paid-credit authorization or spending, billing mutation, or the live in-turn guard under a credit-bearing profile. Billing enforcement and paid-credit opt-in remain open. |
| Cancellation and provider error signals | Offline code drains cleanup on cancellation and maps `unauthorized` and `usageLimitExceeded` to explicit failure classes. A host-gated installed-wheel test also runs normal completion and active-turn cancellation through real disposable user-systemd scopes with the fake AppServer; it verifies `turn/interrupt`, CANCELLED projection and scope cleanup ([test](../tests/unit/test_product_process_controller_recovery.py#L995)). This is offline fake-provider evidence. See [adapter cleanup](../src/agent_harness/providers/codex/adapter.py#L640) and [error mapping](../src/agent_harness/providers/codex/adapter.py#L1574). | The live probes did not trigger logout, usage exhaustion, or those error signals. See [live limits](research/CODEX_LIVE_VERIFICATION.md#L191). | Current-path live use is recorded in sections 371-377 and 389, but no live process-tree cancellation or auth/usage-limit signal was exercised. `execution.process_containment` remains UNKNOWN; the host-gated test does not establish live Codex behavior. |

Current-host follow-up (2026-11-09): the PATH-resolved CLI was a different release than the earlier
pin, and an explicit release-directory candidate reported the earlier release when invoked with
isolated empty `HOME` and `CODEX_HOME`. The version pin was later removed (section 368). Only
`--version` ran for that candidate; App Server `initialize.userAgent` compatibility on this exact
path remains unverified. Neither check started App Server, read a profile, inspected authentication,
observed quota, or made a model turn. See [section 230](MASTER_PLAN.md#230-pinned-codex-cli-candidate-found-2026-11-09)
.

## Current boundary

The 2026-11-04 authorization covered at most ten subscription threads on Codex
Home, with no credits, reset-credit use, login, or account switching. All ten were
used. Later owner-authorized activity was limited to its recorded actions. Before
the 2026-11-28 owner instruction below, no standing allowance existed for another
S2 check.

Owner authorization update (2026-11-28): the user confirmed that live work is part
of the agreed M2 plan and directed execution of the live actions needed for M2.
This authorizes M2-S2 checks under the scope and limits recorded here. It does not
authorize paid-credit use or top-up.

Current action scope (2026-11-28): the current Product-pinned Codex binary is
`/home/sr/.codex/packages/standalone/releases/0.172.0-x86_64-unknown-linux-musl/bin/codex`
(SHA-256 `ad83b94c093f0cdd8176a6bc8005a461bdf23a759863e157d40f562b8a9d664d`). Two
non-turn `codex-profile verify` checks were authorized for the existing Harness-owned
`codex-home` and `codex-work` profiles. Each performs App Server `initialize`,
`config/read`, `account/read`, and `account/rateLimits/read`; it may update local
credential eligibility and quota-observation records. No Task dispatch or model turn
is included. No login, manual account/profile change, or remote revocation is
included. Both profiles are enabled, ELIGIBLE, and have `allow_credit_use=false`.

Completed 2026-11-28: `codex-profile verify codex-home` succeeded with CLI version
`0.172.0`, state `ELIGIBLE`, billing `SUBSCRIPTION_INCLUDED`, and reason
`AUTH_VERIFIED`. Its quota observation was FRESH and AVAILABLE, with
`SUBSCRIPTION_INCLUDED` billing, source `READ_ONLY_SNAPSHOT`, origin `CHECK_LOGIN`,
and usage of 0% in the primary window and 73% in the secondary window. No Task
dispatch or model turn occurred.

Completed 2026-11-28: `codex-profile verify codex-work` succeeded with CLI version
`0.172.0`, state `ELIGIBLE`, billing `SUBSCRIPTION_INCLUDED`, and reason
`AUTH_VERIFIED`. At 12:18:37 UTC its quota observation was FRESH and AVAILABLE, with
`SUBSCRIPTION_INCLUDED` billing, source `READ_ONLY_SNAPSHOT`, origin `CHECK_LOGIN`,
and usage of 15% in the primary window and 54% in the secondary window. No Task
dispatch or model turn occurred. These are timestamped observations, not a promise
of availability at a later dispatch. Neither check closes the live in-turn guard,
automatic profile switching, or full live isolation criteria.

Owner authorization update (2026-11-30): the user confirms that live tests needed
to complete M2 are authorized within ordinary subscription quota and the current
Product limits. This includes necessary non-turn provider checks and model turns
for named M2 criteria. Use existing approved PRODUCT Roles and enabled
Harness-owned profiles, with one live Task at a time. This supersedes the
verify-only action limit above for M2-scoped testing. Paid use is prohibited:
no paid API use, purchased credits, top-up, or paid fallback. Do not force quota
exhaustion. Before each provider boundary, use fresh billing and availability
observations; stop if billing is METERED or UNKNOWN, credits are reported, ordinary
quota is unavailable, the pinned binary or profile identity changes, or an
unexpected write is requested. No calibration or evaluation Tasks are authorized.
This authorization does not cover unrelated provider work or bypass a product
isolation gate. Managed UI login remains disabled until configuration containment
is established through startup and post-auth reload.

Stop before further provider use if the pinned binary or profile binding changes,
credential verification fails, billing is METERED or UNKNOWN, ordinary use is
unavailable, credits are reported, or the operation requests an unexpected write.
Do not force quota exhaustion. Any later live Task uses only an existing approved
PRODUCT Role and the current pinned Task limits, one Task at a time, to satisfy a
named M2-S2 criterion; no calibration or evaluation Task is authorized. The M2
objective bounds the total actions to evidence required by the accepted plan. Paid
use, top-up, manual login, and remote account/session mutation remain outside this
authorization.

Paid use is prohibited, including paid API use, purchased credits, top-up, and paid
fallback. Exact CLI candidates, current source behavior, and evidence status are
technical findings. Developer and Reviewer/Tester activation and prior live Task
use are recorded elsewhere.

## Current M2-S2 non-turn verification (2026-11-30)

At 2026-11-30 11:02 UTC, `codex-profile verify codex-work` returned SUCCESS, state
ELIGIBLE, reason `AUTH_VERIFIED`, CLI version `0.172.0`, and billing
`SUBSCRIPTION_INCLUDED`. The stored CHECK_LOGIN observation was FRESH when read,
with availability AVAILABLE, primary-window usage 4% of 300 minutes, and
secondary-window usage 84% of 10080 minutes. The Product catalog still has the
profile enabled with `allow_credit_use=false`. This was a non-turn provider check:
no Task dispatch or model turn occurred. It establishes only this timestamped
credential/billing/quota observation, not live isolation or M2 acceptance.

At 11:07 UTC, `product-runtime-inspect` reported generation 35 RUNNING while its
process was ABSENT, `recovery_only=false`, and the owner lock AVAILABLE. No START
or STOP request was issued. A read-only Task inventory did not complete, so the
Task queue and recovery effects remain unaudited; no live Task was started.

## Current live workflow evidence (M2-W2, 2026-11-28)

A read-only inspection of Product Task, Run, invocation, and review metadata found
two additional live Codex workflow runs. Each Run has six Steps in
`Developer -> Reviewer -> Developer -> Reviewer -> Developer -> Reviewer` order,
three `REJECT` reports, and two `TO_DEVELOPER` handoffs. Each Step has a matching
Codex invocation record with phase `RECEIVED`, a retained receipt, and a receipt
digest. The current Product owner metadata captured in this audit separately reports
`CODEX_PROCESS_BOUND_V1`.
Artifact text and receipt bodies were not read.

- `task.submission.7af2ace607fa48b9b2a505d183696b37`, Run `run.1`, snapshot
  `snapshot.agent-harness-9`, Task revision 21, Run revision 36: `COMPLETED` with a
  stored user-review decision `APPROVED` after the three Reviewer rejections.
- `task.submission.45ce42a77824428c94357e3771050979`, Run `run.1`, snapshot
  `snapshot.agent-harness-10`, Task revision 17, Run revision 34:
  `WAITING_FOR_APPROVAL` after the same three-round exhaustion boundary, with no
  stored user-review decision.

This demonstrates the bounded three-round live workflow, two rework returns, and
the user-review boundary after exhaustion. It strengthens M2-W2 live evidence but
does not establish every W2 failure case or close M2. Live provider cancellation,
automatic recovery and quota-wait continuation, profile switching, and full
isolation remain open. No new Task or provider call was made during the read-only
workflow inspection.

An exact retry of the existing Product review POST was then applied to the stored
`APPROVED` decision for `task.submission.b41cc64d7203413d8085752cbac82b80`, Run
`run.1`, result artifact `artifact.result`. Before replay, the Task was
`WAITING_FOR_APPROVAL` at revision 5 and the Run was `RUNNING` at revision 6.
After replay, the Task was `COMPLETED` at revision 8 and the Run was `COMPLETED`
at revision 8. The existing single Step and RESULT artifact remained unchanged;
closure retained one USER_REVIEW artifact. The request applied the stored user
decision without recording a new decision or dispatching a provider, starting a
model turn, observing quota, changing an account or credential, or using paid
credits. M2 remains open; this closure does not establish the remaining recovery,
isolation, billing, or provider-cancellation evidence.

## Source map

- [Codex ProductRunner composition](CODEX_RUNNER.md): pinned inputs, composition and current live gaps.
- [Codex profile home](CODEX_PROFILE_HOME.md): generated profile, environment, config and validation.
- [Codex adapter](CODEX_ADAPTER.md): current app-server exchange, approvals, guard and cancellation.
- [Codex quota observation](CODEX_QUOTA.md): read-only quota and fail-closed billing classification.
- [Developer control handoff](DEVELOPER_CONTROL_HANDOFF.md): offline-mediated control acceptance and limits.
- [2026-11-04 live record](research/CODEX_LIVE_VERIFICATION.md): historical live results and observed failures.
