# Codex credential provisioning protocol

Status: proposed; independent review accepted this draft. Product acceptance and
complete lifecycle implementation remain open. The accepted M2-S1b offline slice adds
offline refusal for non-null Codex credential references; it does not resolve
references or establish authentication. No live authentication evidence, account
mutation, or permission to use credentials is established here. M2-S1 remains open.

## Implementation status (M2-S1c, offline)

Implemented and tested offline only (fake verifier; no provider call, login or auth.json read):

- Durable per-profile eligibility record in
  [`credential_store.py`](../src/agent_harness/providers/codex/credential_store.py): one SQLite
  file, `<profiles_root>/<profile_id>/credential-eligibility.sqlite3` (mode 0600, existing-only
  open plus explicit initialize, append-only history, revision compare-and-set, triggers that
  refuse revision skips and deletion). It stores the opaque profile ID, lifecycle state, a fixed
  reason code and the auth-file metadata identity only. This slice models four states: `ABSENT`,
  `PRESENT_UNVERIFIED`, `ELIGIBLE`, `QUARANTINED`. `PROVISIONING` and `LOCAL_REMOVED` belong to
  the unimplemented provisioning and removal operations and are not representable yet.
- Transitions: `ELIGIBLE` is reachable only through the private promotion used by
  `verify_authentication` (from `PRESENT_UNVERIFIED`, bound to the same identity). Public
  transitions are `ABSENT` to `PRESENT_UNVERIFIED` or `QUARANTINED`; `PRESENT_UNVERIFIED` to itself
  (identity rebind), `ABSENT` or `QUARANTINED`; `ELIGIBLE` to `PRESENT_UNVERIFIED` (same identity)
  or `QUARANTINED`; `QUARANTINED` to `ABSENT` or `PRESENT_UNVERIFIED` only.
- Authentication verification in
  [`credential_eligibility.py`](../src/agent_harness/providers/codex/credential_eligibility.py)
  behind an injected `CredentialVerifier` port, under the held profile lock: from `ELIGIBLE` it
  durably invalidates to `PRESENT_UNVERIFIED` before the verifier is called, re-observes the file
  identity, and sets `ELIGIBLE` only on a fixed `SUCCESS` outcome with the identity unchanged.
  If the start state was `ELIGIBLE` and the file identity differs from the record, it quarantines
  (`AUTH_FILE_CHANGED`) and refuses before the verifier runs; the rebind-and-verify path exists
  only for a `PRESENT_UNVERIFIED` start. `QUARANTINED` is refused.
  Unauthorized, malformed, billing-unknown, ambiguous, unrecognized or raising results, and an
  unsafe or account-mismatched file change, quarantine (a safe change made by the verifier's own
  child under the held lock is an accepted own refresh, see below); `FAILED`, `UNSUPPORTED` and cancellation leave `PRESENT_UNVERIFIED`.
  The real verifier is `CodexAppServerCredentialVerifier`
  ([`credential_verifier.py`](../src/agent_harness/providers/codex/credential_verifier.py), see below).
- Task and quota gate: `CodexAppServerAdapter` and the Codex quota observation (direct, scoped and
  owner-mediated entry points) call `require_eligible_credential` under the profile lock before
  the launch specification is built, then `confirm_launch_identity` against the identity pinned
  by `prepare_launch`. Every state other than `ELIGIBLE`, a missing, corrupt, busy or
  other-profile record, and an auth file that is missing, unsafe or different from the recorded
  identity refuse with `CodexCredentialNotEligibleError` (a `CodexNonProviderError`, recorded as
  not started) or `CodexQuotaCredentialNotEligibleError`. A changed, missing or unsafe file under
  an `ELIGIBLE` record durably moves the profile to `QUARANTINED` first.
- `observe_auth_file` is the explicit local observation/recovery operation (never produces
  `ELIGIBLE`). No UI, rotation or removal operation exists.
- Owner process-use spawn path: the owner launch handler in `product_owner_operation.py` calls
  `require_eligible_credential` under the held profile lock before the launch handler is entered;
  a refusal is a clean `ProductProcessUseRequestRejected` (nothing spawned).
- Account check: `select_agent` skips a candidate whose observed `account_id_sha256` differs from
  the catalog hash (both present); the adapter refuses before `thread/start` when the `accountId`
  of its own `account/rateLimits/read` differs from the catalog hash of the profile (injected as
  `account_hash_lookup` in `compose_codex_runner`; absent hash or absent accountId means no check).

Operator commands (owner only; no UI login):

    python -I -m agent_harness.control_plane.operator codex-profile observe <profile> --profiles-root <root>
    python -I -m agent_harness.control_plane.operator codex-profile verify  <profile> --profiles-root <root>

Both take the profile lock without waiting (busy is refused) and print one JSON line with fixed
codes. `observe` creates the ABSENT record when none exists, then runs `observe_auth_file`
(`QUARANTINED` or `ABSENT` to `PRESENT_UNVERIFIED` or `ABSENT`). `verify` runs
`verify_authentication` with the real verifier: it starts the owner-configured App Server in the
profile's isolated home (systemd scope), sends `initialize` (userAgent version must equal the pin),
`config/read`, `account/read` and `account/rateLimits/read` only, with no thread and no model turn,
and maps the answer: authenticated ChatGPT subscription account to `SUCCESS`; authentication
required or no account to `UNAUTHORIZED`; metered, unsupported or unresolved billing to
`BILLING_UNKNOWN`; version mismatch, process or protocol failure or a changed file to `FAILED`
(stays `PRESENT_UNVERIFIED`); unprovable process containment to `AMBIGUOUS`. `verify` is a live
provider call: only the owner runs it. Provisioning step the owner runs in a terminal first, with
only `CODEX_HOME` in the environment:

    env -i CODEX_HOME=<profiles-root>/<profile>/codex <pinned codex binary> login

Then `observe`, then `verify`.

The operator CLI and Product API verify responses include `observed_billing` alongside
`observed_cli_version`, reporting `SUBSCRIPTION_INCLUDED`, `METERED`, or `UNKNOWN` from the read-only
quota observation, or `NOT_OBSERVED` when no observation completed.

Own token refresh (engineering decision of the lead, 2026-11-24, owner delegated technical
decisions): when a Task, quota or verifier child exits while the Harness still holds the profile
lock, `reconcile_own_refresh` re-inspects `auth.json` metadata. If it changed but is still safe
(regular file, owner-only mode, single link, Harness owner) and, where both hashes exist, the
observed account hash equals the catalog hash, the record moves `ELIGIBLE` to `ELIGIBLE` with the
new identity and reason `PROVIDER_REFRESH_OBSERVED` (history stays append-only). `verify` applies
the same rule at its post-verifier identity recheck, so one `verify` suffices after a refresh. An
unsafe or missing file, or an account-hash mismatch, quarantines. A change found at the gate
outside the Harness's own lock window quarantines as before. Tradeoff: a same-uid writer inside
the Harness's own lock window is not detected; account identity is enforced by comparing the
observed and catalog account hash instead of inode and mtime, acceptable for a single local owner.

Known limits: the gate is client-side (adapter, quota observer and owner launch handler). The
record binds the profile ID, not a profile revision.
Unscoped `observe_codex_quota` runs the gate without the profile lock. The commands take the lock
only (no systemd leftover-unit cleanup). The lock path is not checked
against `<profiles_root>/<profile_id>/profile.lock`. A failed final pre-spawn identity recheck
refuses but quarantines only at the next gate call. If persisting an invalidation fails,
verification is refused and an `ELIGIBLE` record stays usable while reads work; this deviates from
the fail-closed text of the verification section (owner decision pending). A same-uid process in the
child's parent directory could forge the store, so the store is not tamper-evident. This does not
close M2-S1.

## Evidence and scope

Implemented facts in the current repository:

- The Codex profile layout is Harness-owned and per profile. `prepare_profile_home`
  creates it under an explicit root, and the generated config selects the `file`
  credential store. See [profile home](CODEX_PROFILE_HOME.md#layout) and
  [generated config](CODEX_PROFILE_HOME.md#generated-configtoml), implemented in
  [`profile_home.py`](../src/agent_harness/providers/codex/profile_home.py#L223)
  and [its config constant](../src/agent_harness/providers/codex/profile_home.py#L52).
- `build_child_environment` constructs a fixed environment and does not copy
  environment variables. `verify_home_integrity` refuses `.env` and `.env.*`,
  while allowing `auth.json` as provider runtime state without parsing it. See
  [profile-home integrity](CODEX_PROFILE_HOME.md#home-integrity-check) and
  [`profile_home.py`](../src/agent_harness/providers/codex/profile_home.py#L298).
- The adapter calls `prepare_launch` while holding the per-profile lock before
  proceeding with its app-server exchange. See
  [`adapter.py`](../src/agent_harness/providers/codex/adapter.py#L782).
- The configuration contract permits an optional `credential_ref`; the reference
  identifies a secret namespace/key and does not contain a credential or prove
  that a safe storage mechanism exists. See [configuration contracts](CONTRACTS.md#configuration-models).
- Codex Product composition now refuses an unsupported non-null `credential_ref`
  before its Task adapter or quota observer performs provider work. ProductRunner
  also skips a pinned snapshot profile containing such a reference. The current
  implementation is an offline refusal gate only; no secret resolver exists.
- The 2026-11-04 live record began with an already logged-in profile and tested no
  provisioning, account switch, or login. See the opening scope in the
  [live verification record](research/CODEX_LIVE_VERIFICATION.md).

These facts do not establish a credential lifecycle, secure auth-file metadata
checks, current authentication, or provider-side revocation behavior. The rules
below are proposed requirements unless specifically labeled unverified.

## Current upstream documentation check

Pinned implementation research for Codex device authentication is recorded in
[CODEX_DEVICE_AUTH_0.172.0.md](research/CODEX_DEVICE_AUTH_0.172.0.md). It is a
static review of official tag `rust-v0.172.0` at commit
`3d86e43b075adeba2193ec5c22ac92f55afd82e6`; it provides no live-authentication
evidence and does not close M2-S1.

Checked 2026-11-09 against the official [Codex authentication documentation](https://developers.openai.com/codex/auth).
It documents `file` storage in `auth.json` under `CODEX_HOME`, as well as `keyring`, `auto`, and
`ephemeral` alternatives. The Harness profile generator explicitly selects `file`; `auto` is not
used, so its documented keyring-to-file fallback is outside the Harness configuration.

The same documentation says `codex login status` reports the active authentication method. It does
not establish that this command verifies a current remote session, workspace identity, billing
classification, or eligibility for a Task or quota request. Treat it as an unimplemented local
status observation unless a separate bounded provider test establishes stronger semantics. This
documentation check does not authorize a login, status probe, credential use, or model turn.

## Reference and data boundaries

Proposed requirements:

- The only public credential reference is the opaque `profile_id` already bound
  to an `AccountProfile`. It resolves to that profile's Harness-owned CODEX_HOME.
  Callers do not supply paths, usernames, tokens, API keys, or native auth-file
  contents.
- `credential_ref` remains optional in draft configuration. For this Codex
  proposal, any non-null `credential_ref` is unsupported and must be rejected at
  profile preflight; it is not an alternate credential source. A profile name,
  account label, or status field is metadata, never credential material or proof
  of authentication.
- Credential bytes may persist only in the provider-native auth file inside the
  selected profile's CODEX_HOME. They necessarily exist transiently in provider
  process memory when used. No raw credential enters normal configuration,
  Task/Run snapshots, journals, reports, logs, fixtures, diagnostics, or command
  arguments.
- Do not import, copy, link, or fall back to another Codex home. Do not inherit
  `OPENAI_API_KEY`, `CODEX_API_KEY`, other ambient credential variables, or
  credentials from a shared keyring. No shared keyring or generic secret vault is
  part of this proposal.
- Do not parse, transform, synthesize, or claim compatibility with undocumented
  provider auth-file fields. The provider-native file format and any machine
  binding semantics remain unverified.

## Lifecycle states

Proposed local control states describe Harness knowledge only; none asserts the
provider account's actual authorization state:

| State | Meaning | Permitted use |
|---|---|---|
| `ABSENT` | No acceptable auth file is present. | Refuse Task and quota operations; an explicitly authorized provisioning operation may start. |
| `PROVISIONING` | An explicitly started, isolated provisioning operation is in progress. | Refuse Tasks and quota operations for this profile. |
| `PRESENT_UNVERIFIED` | A regular file is present, but no successful supported provisioning or non-turn authentication evidence is recorded. | Refuse Tasks and quota operations; explicit provisioning or authentication verification may run. |
| `ELIGIBLE` | Required local checks pass and the latest allowed non-turn provider authentication observation succeeded for the same pinned profile. | Candidate for separate live-admitted Task and quota operations; not permission by itself. |
| `QUARANTINED` | File identity, safety, provider response, or lifecycle evidence is missing, malformed, conflicting, or changed unexpectedly. | Refuse provider operations; require explicit local recovery or removal. |
| `LOCAL_REMOVED` | The local profile credential file was removed through the explicit local-removal operation. | Refuse Task and quota operations; provisioning may start only with separate explicit authorization. |

Transitions and evidence are proposed. Creating a home, finding `auth.json`,
reading account metadata, a prior success, or a quota observation alone must not
set `ELIGIBLE`. Provider-side revocation cannot be inferred from local state and
must not be represented as confirmed unless provider behavior supplies reliable
evidence.

## Operation-specific preflight

All operations below are proposed and currently unsupported. Each requires an
explicit operator action and bounded authorization for that exact operation.
Authorization for provisioning or authentication verification does not authorize
a Task, quota observation, model turn, account switch, or other provider action.
Ordinary startup, Task submission/resume, quota refresh, and health polling must
never provision or verify credentials as a side effect.

### Shared local preflight

Proposed requirements before any operation:

1. Resolve the opaque profile ID through Harness configuration and verify its
   provider identity and pinned profile revision. Reject unknown, deleted,
   mismatched, or path-like references.
2. Acquire the same per-profile exclusive lock used for config regeneration and
   launch. Refuse if another operation owns it.
3. Re-prepare and validate the Harness-owned home. Refuse symlinks, foreign-owned
   components, wrong file types, unexpected links, path escapes, or unsafe
   permissions. Verify the generated configuration, fixed child environment,
   absence of forbidden `.env` sources, and expected provider binary/version
   where relevant. Offline checks do not establish credential validity.

The current implementation checks metadata for a present `auth.json` without
reading its contents, enforces the eligibility record (see the implementation
status above) and rechecks the observed identity immediately before adapter or
quota process launch. It does not authenticate the profile or prevent a later
same-user file change. The
profile-home implementation details are recorded in
[CODEX_PROFILE_HOME.md](CODEX_PROFILE_HOME.md#credential-lifecycle-status).

### Provisioning preflight and transition

Provisioning may begin only from `ABSENT`, `PRESENT_UNVERIFIED`, or
`LOCAL_REMOVED`, after separate explicit authorization. It acquires the profile
lock, enters `PROVISIONING`, and refuses concurrent Task or quota work. It may
create or replace the native auth file only through a future documented and
independently verified provider flow bounded to this CODEX_HOME. On a confirmed
local completion, perform the proposed safe-file metadata check and transition
to `PRESENT_UNVERIFIED`; do not transition directly to `ELIGIBLE`. If the file is
missing, malformed under a future documented parser, replaced unexpectedly,
truncated, unsafe, unreadable, or changes during the operation, transition to
`QUARANTINED`. Ambiguous completion or uncertain process cleanup also yields
`QUARANTINED`; do not repair, overwrite, or retry implicitly.

### Authentication-verification preflight and transition

Authentication verification may begin from `PRESENT_UNVERIFIED` or `ELIGIBLE`,
after separate explicit authorization. It is a narrowly bounded provider
operation that must not start a model turn or perform account mutation. From
`ELIGIBLE`, the Harness must first, while holding the profile lock, durably
invalidate the existing eligibility record and persist `PRESENT_UNVERIFIED`.
The invalidation must be acknowledged as durable before any verification process
starts. If persistence fails, refuse verification and fail closed for Task and
quota operations until state storage is recovered; do not rely on an in-memory
state change. A crash or cancellation after durable invalidation must leave the
profile non-eligible.

After invalidation, verification first requires a regular, non-symlink
`auth.json`, owned by the Harness user with no group/other permissions; inability
to check this safely refuses the operation. It binds evidence to the profile
ID/revision and auth-file identity observed under lock and rechecks that identity
before completion. Only a fresh supported non-turn success with evidence durably
bound to the same profile and file identity may persist `ELIGIBLE`. The state
and evidence must be recorded so a crash before durable success leaves
`PRESENT_UNVERIFIED`. A definitive unauthorized result, file replacement,
malformed response or file, unsafe metadata, unreadable state, unknown billing
effect, or ambiguous completion transitions to `QUARANTINED`. Other failures,
including cancellation or crash after invalidation, leave the profile
`PRESENT_UNVERIFIED` unless uncertainty requires quarantine. No failure path may
restore the prior `ELIGIBLE` state. Unsupported or unverified authentication
behavior must be refused and leaves the profile `PRESENT_UNVERIFIED`; it does
not grant Task or quota eligibility.

### Task and quota preflight

Credential-consuming Task and quota operations may begin only from `ELIGIBLE`,
after the separate live-admission and per-operation authorization, Spending
Guard, billing, process-boundary and other applicable gates pass. Recheck profile
revision, generated config/environment, safe auth-file metadata and bound file
identity immediately before use under the lock. Missing, changed, malformed,
unsafe, unreadable, stale, or unverifiable evidence refuses the operation and
quarantines the profile. A quota operation is credential-consuming even though
it is not a model turn; it must not be conflated with the narrower authentication
verification above. No authentication check may be introduced as a background
side effect of quota observation.

### Local removal and quarantine recovery

Local removal is an explicit operator operation from any non-`PROVISIONING`
state, with the profile lock held and safe file identity verified. It removes
only this profile's native auth file and transitions to `LOCAL_REMOVED` only
when removal is confirmed. Any uncertainty leaves `QUARANTINED`. A quarantined
profile refuses provider operations; only bounded local inspection, explicit
local removal, or a separately authorized recovery/provisioning action may
proceed. Resolution returns to `ABSENT` or `PRESENT_UNVERIFIED`, never directly
to `ELIGIBLE`.

## Provisioning operation

Proposed requirements for any later supported provisioning implementation:

- Provisioning must be a separate, explicit operator action tied to one opaque
  profile ID, with clear local profile selection and no automatic login on Task
  startup, resume, quota refresh, or periodic health check.
- It must hold the profile lock for the whole operation, use the generated
  Harness-owned CODEX_HOME, fixed config and allowlisted environment, and prevent
  concurrent provider Tasks for that profile. It must not pass credentials in
  arguments, environment variables, prompts, logs, or shell history.
- It must not invoke `account/login/start` or another native login flow until the
  exact provider-supported, non-model-turn behavior, browser/device handoff,
  file writes, billing consequences, and cancellation behavior have been
  independently established. The current method policy explicitly denies
  `account/login/start`; see
  [`method_policy.py`](../src/agent_harness/providers/codex/method_policy.py#L39).
- If an approved provider-native flow cannot be bounded to the selected CODEX_HOME
  and safely collect its result, provisioning is unsupported. Refuse before
  starting it. Do not offer a manual copy-from-home workaround.
- After a future supported operation, verify local file safety without exposing
  bytes, then require separate non-model-turn authentication evidence. A
  successful file write alone yields `PRESENT_UNVERIFIED`, not `ELIGIBLE`.
- Cancellation, crash, ambiguous completion, unexpected files, or uncertain
  process cleanup yields `QUARANTINED`. Do not retry an ambiguous provider-side
  action automatically.

At present no supported Codex provisioning flow is established. Native login
semantics, interactive handoff, auth-file schema and whether any account read is
non-billable/non-turn remain unverified. Consequently, no provisioning command
is supported by this proposal.

## Rotation, local removal, and provider revocation

Proposed requirements:

- Rotation is a new explicit provisioning action. If the profile is `ELIGIBLE`,
  first acquire its lock and durably transition it to `PRESENT_UNVERIFIED` before
  modifying or replacing the file; the durable invalidation must complete before
  rotation begins. Rotation then follows the provisioning state transitions.
  Until fresh verification succeeds, refuse Task and quota use. A changed file
  identity invalidates prior eligibility; no silent reuse or automatic
  restoration from backups is allowed. Failure to persist invalidation refuses
  rotation and fails closed for Task/quota operations; a crash or cancellation
  after invalidation leaves the profile non-eligible, with ambiguous changes
  quarantined.
- Local removal deletes only the selected profile's auth file after an explicit
  operator request and a verified exclusive lock. If safe deletion cannot be
  proved, quarantine and report local removal as incomplete. Removal does not
  revoke provider-side sessions or credentials.
- Provider-side revocation is a separate action or external account event. Do
  not claim it occurred because the local file was deleted. Until a documented
  and independently verified revocation API and outcome exist, Harness must not
  initiate revocation and must report remote revocation status as unknown.
- If provider authentication later reports unauthorized, quarantine the local
  profile for Tasks, preserve only sanitized error classification, and require
  explicit operator action. Do not auto-login, rotate, switch accounts, or retry
  a model turn.

## Diagnostics and checks

Proposed diagnostics use fixed error codes and non-secret context only: opaque
profile ID, operation category, lifecycle state, and a bounded native error code
only when its safe allowlist is established. Never log or return auth-file bytes,
token fragments, usernames, account identifiers, environment dumps, command
arguments that contain credentials, raw provider payloads, or file-content hashes.
Avoid arbitrary filesystem paths in user-visible errors; the current profile-home
exceptions may include paths and are not a credential diagnostic contract.

Credential checks must not start a model turn. They must not run as a side effect
of ordinary quota refresh or health polling. Any future provider handshake or
model probe requiring a turn is a separate action requiring its own explicit
authorization and spending limits; absent that authorization, refuse.

## Conditions before live admission

M2-S1 remains open until all of the following are independently evidenced:

- an accepted credential-reference and lifecycle contract;
- an accepted implementation and evidence for bounded non-turn authentication
  verification, including durable invalidation of prior eligibility before
  re-verification and crash/cancellation behavior that cannot restore stale
  eligibility;
- accepted per-use Task and quota credential-consumption gates that require
  current eligible state and recheck the pinned profile and auth-file evidence;
- a supported, bounded provisioning and local-removal implementation, or an
  explicit product decision that provisioning is unsupported. That decision
  does not waive non-turn authentication verification or per-use Task/quota
  enforcement for any profile admitted to execution;
- safe auth-file metadata handling and refusal-path coverage without secret
  fixtures or output;
- current provider documentation and independent verification for every native
  login, authentication-check, rotation, and revocation behavior relied upon;
- a current, separately authorized live check showing that the selected profile
  authenticates through the isolated Harness home without a model turn;
- current binary/version, process/environment/config isolation, billing and
  Spending Guard evidence, with no assumption that the historical 2026-11-04
  authorization or model-turn allowance remains available;
- explicit bounded authorization for any live provider operation, account
  mutation, or model turn. This proposal grants none.

Until then, startup remains `FIXED_FAKE_V1`; a profile's existing `auth.json`
does not make it eligible for live execution.
