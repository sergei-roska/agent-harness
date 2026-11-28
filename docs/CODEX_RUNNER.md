# Codex ProductRunner composition

Status: independently accepted local composition for the ProductRunner interfaces. The combined
offline checks passed; see [MASTER_PLAN](MASTER_PLAN.md) section 103. The explicit Product Runtime
Codex path and owner-authorized live Tasks are recorded in [MASTER_PLAN sections 371-377](MASTER_PLAN.md#371-first-live-developer-task-on-the-product-path-2026-11-25).
This does not claim full provider or isolation acceptance. The library composition itself starts
no process and reads no ambient configuration.

## Explicit setup

Callers provide the binary path, Harness-owned profiles root, child PATH, scope settings and
optional client limits. There is no CLI version pin: the adapter observes `initialize.userAgent`
and the quota reader records the observed version in its result, for audit only. A missing or
unparseable version is recorded as `unknown` and does not refuse the run.

```python
composition = compose_codex_runner(
    CodexRunnerSettings(
        codex_binary=codex_binary,
        profiles_root=profiles_root,
        path="/usr/bin:/bin",
        scope=ScopeSettings(),
    )
)
runner = ProductRunner(
    ...,  # project stores, catalog and workspaces
    adapter_factory=composition.adapter_factory,
    quota_observer=composition.observe_quota,
    process_boundary=composition.process_boundary,
    settings=composition.runner_settings,
)
```

The adapter factory verifies selected Agent/Profile Codex lineage, creates one adapter per
factory call, and passes through the Task-bound workspace resolver. The quota port calls only
`observe_codex_quota_scoped`; its maximum usage is the highest percentage across top-level
primary/secondary windows and every present rate-limit bucket window. If there are no windows,
the maximum is `None`. Account identity is passed only as its SHA-256 digest. Quota errors
propagate to ProductRunner, whose selection path treats the profile as ineligible. Existing
runner rules keep METERED billing ineligible.

The process-boundary port uses `acquire_profile`, which takes the profile lock before inspecting
or stopping leftover units. It reports `empty=True` only after successful acquisition and
leftover clearing, and releases a held lock in `finally`. Busy, unavailable and unverified
boundaries report `empty=False`.

`CodexNonProviderError` is registered in `runner_settings`, so a definite pre-provider failure
is recorded as NOT_STARTED. The composition fixes `max_unverified_failure_retries` at one while
the usage-limit and authentication signals remain unverified.

## Verification and remaining gaps

The historical [live verification record](research/CODEX_LIVE_VERIFICATION.md) verified selected
protocol shapes of an earlier CLI release, one approval round trip and process-group teardown on
the earlier adapter, plus one pathname attempt to connect to the user bus. Later owner-authorized
Product Tasks and a direct adapter turn are recorded in [MASTER_PLAN sections 371-377 and 389](MASTER_PLAN.md#371-first-live-developer-task-on-the-product-path-2026-11-25).
They establish selected current-path use, not complete isolation or billing enforcement. The
remaining live gaps include `initialize.userAgent`, `skills/list`, usage-limit/auth signals,
process-tree cancellation, automatic profile switching, and residual bus escape risk. An
observed CLI version grants no live authority, and the offline composition tests remain fake-only.

The end-to-end ProductRunner scenario with the real Codex adapter, actual disposable systemd
user scope and fake app-server must be run only where a user manager is available. Any such
result remains fake-server integration evidence, not real provider or model acceptance.
`tests/unit/test_codex_product_runner.py` covers the scoped quota read, approval journal, receipt,
workspace checkpoint, product projection, result artifact, review closure, scope cleanup and
TEST_ONLY provenance refusal. The current disposable user manager ran this path successfully.
