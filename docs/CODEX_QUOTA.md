# Codex read-only quota observation (M2-01d)

Status: implemented and tested against a scriptable fake app-server; run once against the real
`codex` 0.166.0 only for an empty, unauthenticated profile (result: AUTH_REQUIRED). The
authenticated path (real windows, credits, plan types) has never been observed. Not wired into
Runtime, scheduling or the UI. Code: `src/agent_harness/providers/codex/quota.py`. Tests:
`tests/unit/test_codex_quota.py`, fake `tests/codex_quota_fake_server.py`, opt-in live
`tests/unit/test_codex_quota_live.py` (needs `AGENT_HARNESS_CODEX_BIN` and
`AGENT_HARNESS_LIVE_CODEX=1`).

## API

```python
settings = CodexQuotaSettings(codex_binary=abs_path, profiles_root=abs_root, path="/usr/bin:/bin")
result = await observe_codex_quota(settings, "profile-id")  # CodexQuotaResult
```

`CodexQuotaResult`: `observation` (`QuotaObservation`), `snapshot` (`CodexQuotaSnapshot` or None),
`unknown_reason`, `cli_version`, `observed_at`. Settings are explicit; nothing comes from the
environment. One short-lived app-server per call, always closed (also on cancellation); no
retry, cache or timer.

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
| `rateLimitReachedType` set, or `ordinaryUsageAllowed` false | EXHAUSTED | see below | - |
| `ordinaryUsageAllowed` true and no reached type | AVAILABLE | see below | - |
| `ordinaryUsageAllowed` absent/null | UNKNOWN (snapshot evidence kept) | see below | INCOMPLETE_SNAPSHOT |
| `account` null, `requiresOpenaiAuth` true (or rateLimits error -32600 "authentication required") | UNKNOWN | UNKNOWN | AUTH_REQUIRED |
| `account` null otherwise | UNKNOWN | UNKNOWN | NO_ACCOUNT |
| apiKey, amazonBedrock, gcp (rate limits are not read) | UNKNOWN | METERED | QUOTA_NOT_APPLICABLE |
| unrecognized account type | UNKNOWN | UNKNOWN | UNSUPPORTED_ACCOUNT |

`reset_at` is only set when EXHAUSTED: the latest `resetsAt` among windows reporting
`usedPercent >= 100`; otherwise None. It is a hint, not proof of renewal.

ChatGPT billing (fail closed): METERED when the plan type contains `usage_based`, the reached
type is a `*_credits_depleted` value, or credits show `hasCredits` or `unlimited` true. UNKNOWN
when credits lack a boolean `hasCredits`, an `individualLimit` is present, `spendControlReached`
is true, or both plan types are missing/`unknown`. Otherwise SUBSCRIPTION_INCLUDED (credits
absent or `hasCredits` false). Evidence: `READ_ONLY_SNAPSHOT`, reference
`codex app-server account/rateLimits/read <cli version>` (billing evidence names
`account/read + account/rateLimits/read`, or `account/read` for non-ChatGPT accounts);
`observed_at` is the local UTC time after the response. UNKNOWN results without a snapshot carry
no `observed_at`.

`CodexQuotaSnapshot` holds raw windows (`used_percent`, `window_duration_mins`, `resets_at` unix
seconds), account kind, plan type, limit id, reached type, `ordinary_usage_allowed`, credit
flags, `spend_control_reached` and `account_id_sha256` (SHA-256 of the opaque `accountId`). It
never holds an email, workspace name, token, credit balance or reset-credit detail. Windows come
from the `rateLimits` bucket only.

## Errors

`CodexQuotaProcessError` (launch, exit, timeout, unverified containment) and
`CodexQuotaProtocolError` (JSON-RPC error other than auth-required, policy refusal, malformed
result) carry no provider output. Profile-home errors propagate unchanged. Each call is bounded by
`ClientLimits` (defaults 30 s).

## Open items

- Real authenticated responses are unverified (field presence, whether `ordinaryUsageAllowed` is
  populated, plan/credit values); `account/rateLimits/read` may make a backend network call and
  needs the user's authorization before use on a real account.
- Other buckets in `rateLimitsByLimitId` are ignored; exhaustion of a non-`rateLimits` bucket is
  not reflected.
- `spendControlReached=false` alone does not block SUBSCRIPTION_INCLUDED.
