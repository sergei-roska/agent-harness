# Codex local configuration mask: proposed boundary

Status: design proposal, not implemented. Baseline `13dea62`. This boundary
only hides the local system Codex configuration directory. It does not establish
complete native isolation, account billing safety, cloud configuration suppression,
or provider support. Managed UI login remains disabled.

## Objective and evidence

The Codex 0.172.0 pinned source loads `/etc/codex/config.toml`,
`/etc/codex/requirements.toml` and `/etc/codex/managed_config.toml`; see the
[upstream loader](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/config/src/loader/mod.rs).
The adapter checks reported layers after startup, which cannot prevent startup
processing of a foreign layer. A host-only bubblewrap 0.11.1 experiment masked a
synthetic poisoned `/etc/codex` inside a real systemd user scope, including a
simulated second configuration read. A disposable fake process wrote explicitly
bound profile and workspace paths and reported scope membership. This was not an
actual Codex launch, journaled launch, exact observer or authentication test.

## Proposed contract

- Keep the request and owner validation of `build_app_server_argv` unchanged.
  Task data must not supply sandbox arguments. The owner constructs a fixed wrapper
  after its normal request and capsule checks, before the scoped process starts.
- Introduce a new explicitly versioned capsule and process-use intent binding a
  canonical bubblewrap executable identity, file digest and a literal mount-policy
  version. Pin and recheck the binary alongside Codex and the existing executables
  immediately before spawn. Persist the binding before launching. An absent,
  changed or unsupported executable or mount capability refuses launch.
- The initial policy masks the entire `/etc/codex` in the child mount namespace
  before `exec`, and keeps the mask for the lifetime of that process and its
  descendants. Handle the host directory being absent without modifying the host.
  The owner, not the Task, fixes all arguments and mount sources. Identify and bind
  the required profile, workspace, runtime, executable and system paths explicitly;
  verify the resulting access matches the existing supported behavior. The exact
  path allowlist and writable mount set remain an implementation prerequisite.
- A possible Linux primitive is a temporary overlay on `/etc` followed by a
  tmpfs at `/etc/codex`. Its host availability must be checked; no fallback to an
  unmasked launch is permitted for the new policy. A broad root bind used in the
  feasibility probe is not an approved profile isolation policy.
- User namespace, systemd cgroup membership, inherited lock, signals, process
  cleanup, and Codex's own nested sandbox must remain compatible. Unsupported
  hosts fail before provider start, with a useful error. The wrapper must not
  expose ambient CLI homes, credentials, hooks or MCP to the process.

## Existing interfaces and compatibility

`runtime/product_generation.py` validates the exact Codex argv and environment;
`providers/codex/process_use_launch.py` verifies `argv[0]` against the capsule
before calling `build_scope_argv`. Preserve these checks and wrap only the validated
argv inside the owner-controlled spawn path. The direct adapter and quota paths
also launch processes and require equivalent coverage before any broader claim.

`RecoveryCapsuleV2` fixes the executable set and `_ProcessUseIntentV2Base` bounds
it at five. Their decoders and retained journal digests must not be changed in
place. A new version must bind the wrapper and policy in both capsule and intent,
with strict decoding, canonical serialization and cross-checks at admission and
recovery. Continue decoding and recovering old V1/V2 records under their original
semantics; never infer that an old process was masked or change its digest. No
new dispatch under a mask-required policy may use an old capsule. Define the new
version's integration with `verify_capsule_physical_identities`, process-use
intent decoding, owner pin construction and exact-unit observation before coding.
Existing process cleanup must handle both wrapper and provider descendants under
the same exact scope without relying on the wrapper remaining alive.

## Required verification

Use disposable state and a fake AppServer through the real journaled owner launch,
not only a shell wrapper. Confirm scope identity and capture poison-free reads
before initialization and on a simulated reload. Confirm profile and workspace
access, empty and populated host `/etc/codex`, and unchanged host contents. Cover
wrapper absence, digest or policy drift, unsupported namespace/overlay and setup
failure: each refuses before provider spawn, with no untracked process left.
Check cancellation, wrapper death, descendant drain and recovery through the
existing exact-unit observer. Exercise decoding and recovery of old V1/V2 records
and prove no old capsule authorizes the new masking claim. Exercise Task and quota
launches and check identity again before each boundary. Validate real Codex nested
sandbox and authentication separately under the applicable authorization.

Masking local files does not block account-dependent cloud-managed configuration.
Version-specific source review and separate cloud policy containment evidence are
required before enabling managed authentication or claiming startup isolation.
