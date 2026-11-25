# Codex read-only quota observation (M2-01d)

Status: implemented and tested against a scriptable fake app-server, including scoped execution.
Authenticated read-only observations of both Harness-owned profiles were recorded on 2026-11-04
([MASTER_PLAN](MASTER_PLAN.md) section 96); bounded live verification also used this observer
([report](research/CODEX_LIVE_VERIFICATION.md)). Reads sent no model turn. The observer is not
wired into the Runtime owner, scheduling or the UI. Code:
`src/agent_harness/providers/codex/quota.py`. Tests: `tests/unit/test_codex_quota.py`, fake
`tests/codex_quota_fake_server.py`, opt-in empty-profile check
`tests/unit/test_codex_quota_live.py` (requires `AGENT_HARNESS_CODEX_BIN` and
`AGENT_HARNESS_LIVE_CODEX=1`). Product runner composition is a separate d3c slice.

## API

```python
settings = CodexQuotaSettings(codex_binary=abs_path, profiles_root=abs_root, path="/usr/bin:/bin")
result = await observe_codex_quota(settings, "profile-id")  # CodexQuotaResult
```

`CodexQuotaResult`: `observation` (`QuotaObservation`), `snapshot` (`CodexQuotaSnapshot` or None),
`unknown_reason`, `cli_version`, `observed_at`. Settings are explicit; nothing comes from the
environment. One short-lived app-server per call, always closed (also on cancellation); no
retry, cache or timer.

`CodexQuotaSettings.scope` (a `ScopeSettings`, default None) opts in to the profile lock and a
systemd user scope ([Codex scope launch](CODEX_SCOPE_LAUNCH.md)): the observer takes
`<profiles_root>/<profile_id>/profile.lock` (stopping leftover units of the profile first),
regenerates the config and runs the app-server in the scope `agent-harness-<profile_id>-quota<hex>`,
and releases the lock afterwards, also on cancellation. A busy profile raises
`CodexQuotaProfileBusyError` (not eligible now; `holder` names units and pids) before any file is
written or process started; an unusable boundary raises `CodexQuotaBoundaryError` (code
`LAUNCH_BOUNDARY_UNAVAILABLE`, a `CodexQuotaProcessError`). Without `scope` the launch is direct
and unlocked, as before; that is kept only so the offline observer tests stay valid.
Unverified containment in a scoped observation is raised as `CodexQuotaBoundaryError`, keeping the
boundary code.

### Live entry point (scope is not optional)

Any live use (an observation against a real account, or the quota gate before a live Attempt) goes
through the scoped pair, never through an unscoped `CodexQuotaSettings`:

```python
settings = scoped_quota_settings(abs_binary, abs_root, "/usr/bin:/bin")  # scope always set
result = await observe_codex_quota_scoped(settings, "profile-id")
```

`scoped_quota_settings` builds the settings with `ScopeSettings()` unless an explicit one is given.
`observe_codex_quota_scoped` raises `CodexQuotaUnscopedError` (a `CodexQuotaError`, not a process
error) before creating a profile directory, lock file or process when `settings.scope` is None,
then delegates to `observe_codex_quota`. The Task runner calls only this entry point, so an
unscoped observation cannot be reached from it; `tests/unit/test_codex_quota.py` pins the factory,
the refusal (nothing created, nothing started) and a scoped run. `observe_codex_quota` itself stays
unscoped-capable for the offline tests and the opt-in live probes under `tests/`.

## Exchange

Launch through `prepare_launch` (generated config, scratch environment), then exactly:
`initialize`, `initialized`, `config/read` (`includeLayers=true`, checked by
`validate_config_read_layers`; a foreign layer raises `CodexConfigLayerError` before any account
call), `account/read` (`refreshToken=false`), and, only for a ChatGPT account,
`account/rateLimits/read` (`supportsLunaReserve=false`, `excludeResetCreditDetails=true`). All
pass the method policy. No thread, turn, login, switch or reset-credit consume is ever sent.

## Mapping (never infers recovery from percentages or reset times)

| Situation | availability | billing | unknown_reason |
|---|---|---|---|
| primary `rateLimits` has `rateLimitReachedType`, or `ordinaryUsageAllowed` false | EXHAUSTED | see below | - |
| `ordinaryUsageAllowed` true, no reached type in `rateLimits` or any `rateLimitsByLimitId` bucket | AVAILABLE | see below | - |
| reached type only in a non-primary bucket | UNKNOWN (snapshot evidence kept) | see below | OTHER_BUCKET_REACHED |
| `ordinaryUsageAllowed` absent/null, or `rateLimitsByLimitId` unreadable (not an object, non-object entry) | UNKNOWN (snapshot evidence kept) | see below | INCOMPLETE_SNAPSHOT |
| `account` null, `requiresOpenaiAuth` true (or rateLimits error -32600 "authentication required") | UNKNOWN | UNKNOWN | AUTH_REQUIRED |
| `account` null otherwise | UNKNOWN | UNKNOWN | NO_ACCOUNT |
| apiKey, amazonBedrock, gcp (rate limits are not read) | UNKNOWN | METERED | QUOTA_NOT_APPLICABLE |
| unrecognized account type | UNKNOWN | UNKNOWN | UNSUPPORTED_ACCOUNT |

`reset_at` is only set when EXHAUSTED: the latest `resetsAt` among windows reporting
`usedPercent >= 100`; otherwise None. It is a hint, not proof of renewal.

ChatGPT billing (fail closed), evaluated over `rateLimits`, every bucket of
`rateLimitsByLimitId` and the account:

- METERED: any plan type string containing `usage_based`, any reached type that is a
  `*_credits_depleted` value, or any credits with `hasCredits` or `unlimited` true.
- UNKNOWN: any plan type that is not null and not in the subscription allowlist (`free`, `go`,
  `plus`, `pro`, `prolite`, `promax`, `team`, `business`, `enterprise`, `edu`; each exists in the
  vendored generated PlanType enum), including `unknown`, `enterprise_cbp_*`, `ent26`, `sci*`, `edu_plus`,
  `edu_pro`, `self_serve_business_prolite`, future values and non-strings; no plan type at all;
  any `individualLimit` or `spendControlReached` true; unreadable bucket data.
- Strict shapes: `credits` must be null/absent or an object with boolean `hasCredits` and
  `unlimited`; `spendControlReached` null/absent or boolean; `individualLimit` null/absent or an
  object. Any other shape in any bucket gives billing UNKNOWN and availability UNKNOWN with reason
  INCOMPLETE_SNAPSHOT (never AVAILABLE).
- Otherwise SUBSCRIPTION_INCLUDED.

Evidence: `READ_ONLY_SNAPSHOT`, reference `codex app-server account/rateLimits/read <cli
version>` (billing evidence names `account/read + account/rateLimits/read`, or `account/read`
for non-ChatGPT accounts). `observed_at` is the UTC time (from the injected or system clock, which
must be timezone-aware) taken after the response and is set whenever a rate-limits snapshot was
read. Results without rate-limit evidence (AUTH_REQUIRED, NO_ACCOUNT, UNSUPPORTED_ACCOUNT and
the non-ChatGPT QUOTA_NOT_APPLICABLE, which still carries a minimal snapshot with the account
kind) leave `QuotaObservation.observed_at` None; `CodexQuotaResult.observed_at` is always set.

`CodexQuotaSnapshot` holds raw windows (`used_percent`, `window_duration_mins`, `resets_at` unix
seconds), account kind, plan type, limit id, reached type, `ordinary_usage_allowed`, credit
flags, `spend_control_reached` and `account_id_sha256` (SHA-256 of the opaque `accountId`). It
never holds an email, workspace name, token, credit balance or reset-credit detail. The top-level
windows and reached type come from `rateLimits`; `buckets` lists every `rateLimitsByLimitId` entry
(sorted by key) as `CodexQuotaBucket(limit_id, primary, secondary, rate_limit_reached_type)`.

## Errors

`CodexQuotaProcessError` (launch, exit, timeout, unverified containment) and
`CodexQuotaProtocolError` (JSON-RPC error other than auth-required, policy refusal, malformed
result) carry no provider output and do not chain the provider error (`from None`). Unverified
containment is raised as `CodexQuotaProcessError` even after an earlier failure (the earlier
failure is its `__cause__`); under cancellation it is logged and the cancellation propagates. A
naive clock value raises `CodexQuotaError`. Profile-home errors propagate unchanged. Each call is bounded by
`ClientLimits` (defaults 30 s).

## Open items

- Authenticated `plus` and `team` responses have been observed; section 96 records the shapes
  and the exhausted `team` result with null `rateLimitReachedType`. Other plans and exhaustion
  shapes remain unverified. `account/rateLimits/read` may contact the backend; it is read-only
  and must stay separate from model turns. Live notifications omit `ordinaryUsageAllowed`, so
  they cannot be decoded as a complete read snapshot (live finding F5).
- A reached signal in a non-primary bucket only demotes AVAILABLE to UNKNOWN; whether that bucket
  gates ordinary Codex usage is unverified, so it is never reported as EXHAUSTED.
- `spendControlReached=false` alone does not block SUBSCRIPTION_INCLUDED.
