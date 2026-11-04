# Codex ProductRunner composition

Status: independently accepted local composition for the ProductRunner interfaces. The combined
offline checks passed; see [MASTER_PLAN](MASTER_PLAN.md) section 103. This does not claim full
provider or isolation acceptance. It uses the existing Codex adapter, scoped quota observer and
profile scope launcher; composition itself starts no process and reads no ambient configuration.

## Explicit setup

Callers provide the binary path, Harness-owned profiles root, child PATH, declared CLI version,
scope settings and optional client limits. The only version in the code-level live-verification
table is `0.166.0`, matching the adapter protocol pin. Unknown, older and newer versions are
refused before an adapter or quota observation can start. The adapter still checks the actual
`initialize.userAgent` version before starting a thread, and the quota port maps any different
observed version to an UNKNOWN observation.

```python
composition = compose_codex_runner(
    CodexRunnerSettings(
        codex_binary=codex_binary,
        profiles_root=profiles_root,
        path="/usr/bin:/bin",
        cli_version="0.166.0",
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

The code-level version table cites [the live verification record](research/CODEX_LIVE_VERIFICATION.md).
That record verifies selected 0.166.0 protocol shapes, one approval round trip and process-group
teardown on the earlier adapter, plus one pathname attempt to connect to the user bus. Current
scoped and hardened adapter model-turn behavior has not been re-verified live. The record leaves
usage-limit/auth signals, real echo of hardened sandbox exclude flags, approved unsandboxed
commands and residual bus escape risk open. No version string grants live authority and no real
provider run is part of the offline composition tests.

The end-to-end ProductRunner scenario with the real Codex adapter, actual disposable systemd
user scope and fake app-server must be run only where a user manager is available. Any such
result remains fake-server integration evidence, not real provider or model acceptance.
`tests/unit/test_codex_product_runner.py` covers the scoped quota read, approval journal, receipt,
workspace checkpoint, product projection, result artifact, review closure, scope cleanup and
TEST_ONLY provenance refusal. The current disposable user manager ran this path successfully.
