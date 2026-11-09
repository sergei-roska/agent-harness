# M2-S1 live-admission evidence inventory

Date: 2026-11-08. Status: evidence inventory only; M2-S1 and live admission remain
open. This document does not authorize Codex startup, a provider Task, account
mutation, paid use, or a model turn. Evidence from the 2026-11-04 live record is
historical and belongs to the earlier adapter/configuration path; it is not current
live acceptance of the hardened path.

## Evidence matrix

| Boundary | Offline evidence | Historical live evidence (2026-11-04) | Current gap and status |
|---|---|---|---|
| Exact CLI and version | Composition accepts only its explicit version pin and absolute binary path; the adapter checks the `initialize.userAgent` version before starting a thread. See [runner.py](../src/agent_harness/providers/codex/runner.py#L70) and [adapter.py](../src/agent_harness/providers/codex/adapter.py#L846). | The recorded binary was `/home/sr/.local/bin/codex`, `codex-cli 0.166.0`; the real `userAgent` parsed as 0.166.0. See [live record](research/CODEX_LIVE_VERIFICATION.md#L1) and [version verdict](research/CODEX_LIVE_VERIFICATION.md#L84). | A current release-directory candidate reports `codex-cli 0.166.0` under `--version`; see [section 230](MASTER_PLAN.md#230-pinned-codex-cli-candidate-found-2026-11-09). Its App Server `initialize.userAgent` and the hardened adapter path have not been checked live. |
| Mediated controls | Developer v1 has offline-reviewed file/command broker, durable bindings, fixed tools and adapter routing. See [handoff](DEVELOPER_CONTROL_HANDOFF.md#L8) and [section 106](MASTER_PLAN.md#L1253). This evidence uses fake transport; it does not prove native CLI or OS boundaries. | The earlier adapter completed one native approval deny/allow round trip inside the disposable repository. The `/tmp` write bypassed approval and succeeded. See [approval record](research/CODEX_LIVE_VERIFICATION.md#L140). | Current real-binary Developer-mediated tools have no live acceptance. Native tools, all approval paths, approved command behavior, and subprocess/system bus bypasses remain gaps. The earlier run did not exercise the current fixed mediated Developer protocol. |
| Native configuration and instruction suppression | Generated profile homes, strict config, environment allowlist, integrity checks, and pure layer validation are covered offline. The adapter checks the account first, then calls `validate_config_read_layers` after `initialize` and before quota/thread work. See [profile-home config](CODEX_PROFILE_HOME.md#L91), [validator](../src/agent_harness/providers/codex/profile_home.py#L382), and [adapter call](../src/agent_harness/providers/codex/adapter.py#L1007). | The earlier path observed empty native instruction sources and only the generated user plus empty system config layers. It also observed bundled system skills reaching model context. See [instruction verdict](research/CODEX_LIVE_VERIFICATION.md#L50) and [skills verdict](research/CODEX_LIVE_VERIFICATION.md#L68). | Later offline config disables bundled skills and tightens `/tmp` flags, but the hardened effective sandbox flags and bundled-skill suppression have not been re-verified live. Process-level startup sources beyond the explicit environment are not fully audited. Native isolation remains UNKNOWN in the provider capability declaration. |
| Authentication and secret storage | Launch environment is built from scratch and omits API/token variables; `.env` is refused. S1a checks present `auth.json` metadata without reading bytes and rechecks its pinned identity before adapter/quota process launch. The accepted offline S1b gate rejects non-null profile `credential_ref` values before Codex Task or quota provider activity; it does not resolve the reference. See [profile layout](CODEX_PROFILE_HOME.md#credential-lifecycle-status) and [credential protocol](CODEX_SECRET_PROVISIONING_PROTOCOL.md#current-upstream-documentation-check). The official [Codex authentication docs](https://developers.openai.com/codex/auth), checked 2026-11-09, describe file storage under `CODEX_HOME` and `codex login status` as reporting the active method; they do not document that status command as a remote authentication or billing check. | The 2026-11-04 account was already logged in to the `codex-home` Harness profile; no login, account switch or credential provisioning was tested. See [authorization scope](research/CODEX_LIVE_VERIFICATION.md#L3). | Metadata checks and reference refusal do not prove authentication or implement absent/unverified/quarantined eligibility gates. There is no product-accepted secret-reference/provisioning lifecycle. The [proposed credential protocol](CODEX_SECRET_PROVISIONING_PROTOCOL.md) passed independent draft review but grants no credential use. API-key environment override behavior, keyring behavior, token rotation/revocation, and other startup credential sources remain unverified. Existing file-backed auth is not a supported provisioning contract. |
| Billing classification and in-turn guard | Offline quota classification fails closed for METERED/UNKNOWN; the subscription guard checks safe billing and availability and the adapter's in-turn subscription guard is tested with fakes. See [quota rules](CODEX_QUOTA.md#L64), [guard](../src/agent_harness/providers/codex/quota.py#L520), and [adapter preflight](../src/agent_harness/providers/codex/adapter.py#L851). Capability `billing.metered_controls` remains UNKNOWN. | The record observed a plus plan with no credits and no reached-type signal; it did not trigger exhaustion or billing changes. See [quota record](research/CODEX_LIVE_VERIFICATION.md#L38) and [signal limits](research/CODEX_LIVE_VERIFICATION.md#L191). | No current live billing classification, exhaustion handling, or in-turn guard behavior is established. Subscription labels and quota availability do not establish billing enforcement; UNKNOWN/METERED remain refused. |
| Cancellation and provider error signals | Offline code drains cleanup on cancellation and maps `unauthorized` and `usageLimitExceeded` to explicit failure classes. See [adapter cleanup](../src/agent_harness/providers/codex/adapter.py#L640) and [error mapping](../src/agent_harness/providers/codex/adapter.py#L1574). | The live probes did not trigger logout, usage exhaustion, or those error signals. See [live limits](research/CODEX_LIVE_VERIFICATION.md#L191). | Current real signals, teardown behavior under current scoped composition, and classification after interrupted/ambiguous effects remain unverified live. Offline fake tests are not live evidence. |

Current-host follow-up (2026-11-09): PATH resolves `/home/sr/.local/bin/codex` to
`codex-cli 0.167.0`, which is outside the supported `0.166.0` pin. The explicit release-directory
candidate `/home/sr/.codex/packages/standalone/releases/0.166.0-x86_64-unknown-linux-musl/bin/codex`
reported `codex-cli 0.166.0` when invoked with isolated empty `HOME` and `CODEX_HOME`. Only
`--version` ran for that candidate; App Server `initialize.userAgent` compatibility on this exact
path remains unverified. Neither check started App Server, read a profile, inspected authentication,
observed quota, or made a model turn. See [section 230](MASTER_PLAN.md#230-pinned-codex-cli-candidate-found-2026-11-09)
and the official [Codex CLI 0.167.0 release](https://github.com/openai/codex/releases/tag/rust-v0.167.0).

## Current boundary

The 2026-11-04 authorization covered at most ten subscription threads on Codex
Home, with no credits, reset-credit use, login, or account switching. All ten were
used. No new live model-turn allowance is currently recorded. Any new bounded
live-check authorization, including the binary/profile and action limits, must be
obtained before probes; it is not implied by the earlier authorization. A pinned-version candidate
is available, but use of that candidate and its App Server version check still require a new bounded
authorization.

Only two decisions remain user-owned for this inventory: the paid-use scope (if
any), and authorization limits for a new bounded live check. Exact CLI candidates,
current source behavior, and evidence status are technical findings. Developer v1
is definition-approved but not active; this inventory neither activates it nor
retries the previously blocked catalog write.

## Source map

- [Codex ProductRunner composition](CODEX_RUNNER.md): pinned inputs, composition and current live gaps.
- [Codex profile home](CODEX_PROFILE_HOME.md): generated profile, environment, config and validation.
- [Codex adapter](CODEX_ADAPTER.md): current app-server exchange, approvals, guard and cancellation.
- [Codex quota observation](CODEX_QUOTA.md): read-only quota and fail-closed billing classification.
- [Developer control handoff](DEVELOPER_CONTROL_HANDOFF.md): offline-mediated control acceptance and limits.
- [2026-11-04 live record](research/CODEX_LIVE_VERIFICATION.md): historical live results and observed failures.
