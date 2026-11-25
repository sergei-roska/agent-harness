# M2-02a / M2-08b precursor: Codex subscription-only turn guard

Contract status: independently accepted bounded implementation contract (2026-11-04).
Implementation status: independently accepted offline on 2026-11-07; see [MASTER_PLAN section 127](MASTER_PLAN.md#127-m2-offline-codex-subscription-turn-guard-implemented-and-accepted-2026-11-07). This is one bounded part of M2-02, not complete Role authorization or permission to use credits. Existing M2 integration D8 already requires an in-turn guard; its remaining live billing check is a separate gate.

## Boundary and scope

The current ActionAuthorizer sees provider-requested escalation only, not every native shell command, edit or read. It cannot enforce all Developer v1 rules; no Role activation or full M2-02 acceptance follows this change. Keep all METERED/credit-holding profiles ineligible even when their stored allow-credit switch is on. No real model turns or account mutation are authorized. Tests use disposable profiles, fake app-servers and existing real user scopes.

## Required behavior

1. Every Codex adapter execution, under its existing profile lock/scope and after identity/account/config checks, takes a fresh account/rateLimits/read on THAT SAME client before thread/start/turn/start. Use the existing strict quota/billing mapper (factor an additive pure public wrapper if needed; do not duplicate or weaken classification). Allow only AVAILABLE + SUBSCRIPTION_INCLUDED and at least one valid observed window, all observed top-level/bucket windows below 90 percent. Missing/malformed relevant window data, metered/unknown billing, ordinaryUsageAllowed not true, reached signals or >=90 percent block. Reset times never grant permission. There is no switch to disable the guard on the product adapter.
2. A pre-thread guard denial is a typed CodexNonProviderError subclass with sanitized fixed code and no model start. Complete teardown first; its contained flag reflects actual scope-empty termination. The existing runner seals it NOT_STARTED and excludes that profile for the round; unproven containment stays recovery. Provider/protocol failure during the guard read still fails closed before thread/turn, retaining existing error semantics if a definite guard verdict was not obtained. Never fabricate quota exhaustion or claim an adapter-returned NOT_STARTED.
3. For each account/rateLimits/updated notification consumed during the turn, inspect its rateLimits directly: it has NO ordinaryUsageAllowed. A known window >=90, any reached/credit/spend signal, or malformed/unknown relevant quota/billing shape latches a guard stop immediately, before awaiting any backend confirmation. The latch never clears for that Attempt, including a later healthy observation. Normal valid subscription notifications below margin continue. No periodic polling or new app-server/profile acquisition.
4. The existing turn/interrupt then teardown path handles a guard stop. At most once, take a bounded fresh account/rateLimits/read on the same live client to retain confirmation evidence; send interrupt first so a hung read cannot prolong model execution. No re-locking or scoped observer call from inside the already-held profile. A failed/hung confirmation never reopens admission. Drain/close all tasks and the scope before release, including repeated caller cancellation. No detached guard task.
5. A latched guard cannot be returned as SUCCEEDED or mislabeled TIMEOUT/user CANCELLATION. Use a sanitized FAILED provider outcome/native code for guard stop; VERIFIED_QUOTA only with genuine exhausted evidence, otherwise an existing non-quota error kind (no enum/schema changes). Preserve observed effects/actions honestly: incomplete work UNKNOWN, observed settled work may be partial; never claim NONE merely because interruption happened. Preserve cooperative user cancellation/timeout semantics when they initiated stopping first. Approvals arriving after a latched guard are declined through the existing durable journal; do not promise atomic revocation of an already-sent acceptance or zero effects before interruption.
6. Confirmation and preflight use only supported read RPCs and never login/reset-credit/model operations. Guard evidence/messages retain no email/token/raw provider response. Full purchased-credit enforcement is NOT claimed: account snapshot and turn are separate operations, notifications may arrive after work, and native spending behavior is not yet live-verified. Funded profiles stay blocked.

## Verification

Fake scoped server cases: healthy admission; metered/unknown/ordinary-false/90-or-higher/malformed preflight never sends thread/turn; genuine non-provider containment flags and runner turn count; safe notifications continue; thresholds in top-level and other bucket; null reached type at100; malformed notification; no ordinaryUsageAllowed in a notification; credits appear; interrupt-before-confirmation read; failed/hung confirmation; post-stop approvals; late completed notification cannot erase guard; partial/unresolved actions; caller cancellation and cleanup; profile lock free and all scope units empty. Keep default tests offline and preserve existing receipt fingerprints/fixture schemas. Run focused affected tests/tools, independent review, one frozen full suite/build/installed smoke for accepted final code. Required old method-order expectations may change for the added read, never weaken their assertions to hide failures.

## Separate next gates

M2-02b full action mediation, scoped durable approval/revocation and secret isolation need an explicit enforceable boundary. Do not replace it with command string denylists or claim native workspace-write mediates every Role rule. Real hardened Codex/billing verification requires a new explicit live-turn authorization; prior10-thread budget is exhausted. Role v1 remains passive and unactivated.


## Decision-review clarifications

- Sparse rolling notifications that cannot independently establish valid quota/billing metadata
  stop conservatively. Never synthesize ordinaryUsageAllowed.
- Merge contract (2026-11-25, after the first live Developer turn was stopped by a healthy
  notification): when a notification's top-level `planType` is null, the plan from the same
  session's `account/read` is used for billing classification. A reported plan always wins, and
  no other field is merged: windows, credits, reached and spend-control signals are still judged
  only from the notification. With no plan in either place the guard stops as before.
- Validate raw supplied windows before the quota mapper can drop malformed data: a malformed
  secondary/bucket window alongside a healthy primary is unknown, not healthy. Absent optional
  windows differ from malformed supplied ones; at least one valid window is required.
- First stop cause wins. Interrupt, one confirmation and notification drain share the existing
  absolute interrupt deadline; confirmation never adds a new grace period. Containment on a
  pre-thread error is finalized after actual cleanup, not when the denial is first raised.
