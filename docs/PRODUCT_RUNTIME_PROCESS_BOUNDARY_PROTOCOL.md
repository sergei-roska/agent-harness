# Product Runtime provider process-boundary protocol

Status: proposed for independent design acceptance. This protocol is an offline-only design
amendment to the accepted Product Runtime resource, owner, Codex scope, and abandoned-generation
recovery protocols. The fixed Product child remains fake-only until implementation and acceptance
evidence cover this protocol. It authorizes no provider, model, account, paid, or external action.

## Problem

The Product recovery coordinator currently accepts a `ProcessBoundary(profile_id)` callback, while
the fixed child supplies none. Codex constructs scope unit names from a profile ID and a Task-local
Attempt ID, but does not retain the exact unit in durable state. The Codex recovery callback takes a
profile lock and clears every matching unit for that profile. Its executable, profile root, systemd
settings, and manager context are not pinned by the Product owner generation. A later process cannot
prove that a current catalog entry names the same profile home or that a matching unit belongs to the
interrupted Attempt.

An absent callback or missing identity must keep the prior generation fenced. A profile name, lock
release, dead owner PID, or prefix-matched unit is not sufficient cleanup authority.

## Immutable generation capsule

Before `CLAIM_START`, the Runtime bootstrap constructs a canonical, bounded, secret-free recovery
capsule from the exact provider configuration that the generation will use. The Project set and
provider profile set are fixed for the generation. Adding or changing a provider profile's home or
execution settings requires a new generation; the active catalog may still revoke or narrow
permission, and every action boundary must recheck those live restrictions.

The versioned compact ASCII capsule records at least:

- Runtime ID, candidate generation, capsule format, provider ID, and supported adapter/CLI identity;
- exact provider executable and explicitly allowed launcher executable paths, with physical file
  identities, owner/mode checks, and a content digest or revalidated immutable package identity;
- each selected profile ID, exact profile root and home paths, directory identities, and the exact
  pre-provisioned profile lock path and file identity;
- the resolved systemd user-manager identity, UID, runtime-directory and cgroup-root identities,
  launcher environment allowlist, exact `systemd-run`, `systemctl`, and `env` paths and identities;
- every relevant call, join, termination, and cgroup-observation timeout; and
- the explicit Project/profile membership from the generation's pinned configuration.

The capsule contains no authentication bytes, provider session files, prompt content, Task data,
ambient environment, or secret values. It is stored as immutable canonical bytes in the existing
Product invocation store under a generation-qualified key. The store computes its SHA-256 digest.
`CLAIM_START` atomically records that digest in the Product owner history. Every later owner
transition retains it. An orphan capsule written before a failed claim grants no authority. A
recovery child loads only the retained digest, verifies the exact bytes and all physical identities,
and never rebuilds an old capsule from today's catalog or environment. The profile lock file and
profile directories must be provisioned before claim; recovery never creates or replaces them.

The owner-control serialization change is Product-only. Existing `EMPTY_OWNER_ONLY` and
`FIXTURE_DISPATCH` request, receipt, history, and database bytes remain unchanged. Capsule format,
size, profile-count, path, owner, mode, inode, and digest bounds must be enforced before the
capsule can be retained or a generation claimed.

## Exact process-scope journal

Every provider scope launched by the Product Runtime, including a Task Attempt and a quota
observation, has one durable process-use record in the Product provider invocation store. A
versioned additive store extension retains these records without rewriting existing invocation
plans, receipts, session bindings, or live-action rows. The explicit migration sequence must
preflight all stores before mutation, preserve prior bytes and digests, and roll back on any
inconsistent input. Existing nonterminal invocations without process-use evidence stay fenced;
their unit must never be guessed from the current catalog, profile prefix, or Task-local Attempt ID.

Before `systemd-run` can be invoked, the adapter writes an immutable start intent containing:

- a globally unique process-use ID and exact systemd scope unit name;
- Runtime ID, owner generation, and the capsule digest retained by that owner;
- provider ID, profile ID, and the bound profile root and lock identities;
- for a Task execution, the exact Project/Task/Run/Attempt invocation key; for a quota read, a
  distinct observation identity and purpose; and
- the expected launcher/provider executable identities and the intent timestamp.

The unit name contains the profile ID and a collision-resistant process-use token, not only the
Task-local Attempt ID. The same token and capsule digest are included in the systemd unit's
`Description` property, which recovery can read back. The intent commit precedes unit creation.
After systemd confirms that the process entered the requested scope, the adapter durably records
the observed unit identity, including `InvocationID` and `ControlGroup` or equivalent manager
properties needed to distinguish the unit from an unrelated or replaced unit. A lost
acknowledgement leaves an intent whose exact named unit can be reconciled by matching its token
property; it does not authorize adoption. Unit state moves monotonically from intent to observed
to proven-empty. Ambiguous or malformed transitions remain unresolved.

Intent and observation payloads use canonical bounded encoding and content digests. The journal
rejects duplicate process-use IDs, conflicting unit names, out-of-order state transitions, changed
capsule digests, and owner-generation mismatch. Recovery validates the full process-use index and
each retained payload before stopping any unit.

The process-scope journal is an additive format-4 extension of the Product provider invocation
store. Product opening explicitly migrates format 3 to format 4 after all existing store
preflights; a format-2 store migrates through the accepted format-3 migration first. Existing
plans, receipts, digests, session bindings, live-action rows, and historical payload bytes are
preserved exactly. Ordinary store construction never performs these migrations. Corrupt or
unsupported input rolls the migration back. The process-use table is append-only and can bind both
Task invocations and quota observations without changing their existing record payloads.

## Recovery ordering

Abandoned-generation recovery holds the Runtime owner lock and freshly proves the prior owner is
`ABSENT` or `DIFFERENT_IDENTITY`. It then:

1. Loads the exact generation capsule by the digest retained in the prior owner, verifies its
   canonical bytes, identity, owner, mode, paths, executables, profile homes, profile locks, and
   systemd manager context without following symlinks or creating paths.
2. Reads every provider process-use record bound to that generation, including pre-turn Codex
   scopes whose invocation is still `PLANNED` and quota-observation scopes that have no Task.
3. For each unresolved record, queries only its exact recorded unit under the pinned systemd
   context. A present unit must match the durable start intent and any retained manager identity.
   Recovery may stop only that exact verified unit, then must perform a fresh complete cgroup-tree
   emptiness check. An absent unit is accepted only after the manager and cgroup path are both
   freshly observed to contain no process. A missing or mismatched unit identity is not adopted.
4. Verifies the exact profile lock and a fresh profile-unit inventory after stopping recorded
   units. A lock holder not fully attributable to the exact recorded unit, or any unjournaled,
   replaced, or otherwise unknown matching unit, leaves recovery globally unsafe. Unknown units
   are never stopped by wildcard.
5. Only after every affected profile has fresh empty-boundary evidence does the child run the
   existing complete recovery-only Project/Task scan. It may then write the completion marker and
   claim the next generation using the same fixed-resource and capsule digests.

The profile lock being held by the exact old provider scope is expected during recovery. Recovery
does not wait for that lock before stopping the verified unit, since the scoped process inherits
the lock descriptor. It may stop that one verified unit under the Runtime owner lock, then must
prove the scope empty and acquire the pre-existing profile lock before completing the boundary
check. If lock ownership cannot be tied to the recorded scope, recovery remains fenced. No process
is signaled or adopted by PID; systemd operations use the saved exact unit and manager context.

Any missing capsule, stale or replaced path, missing process-use record for an unresolved scope,
unknown unit, busy or mismatched lock, failed systemd query, incomplete cgroup observation, or
journal inconsistency retains `RECOVERY_REQUIRED` and prevents Task reconciliation, `CLAIM_START`,
and dispatch. An old generation without a capsule or exact unit intent is not made recoverable by
looking at current state. Clean STOPPED generations still use the accepted normal drain protocol.

## Interfaces and implementation sequence

The profile-only `ProcessBoundary(profile_id)` port is replaced by a typed boundary request bound
to Runtime generation, capsule digest, provider/profile, process-use ID, exact unit, and optional
RunScope/Attempt. The provider adapter receives an intent writer before any scoped child can start.
The recovery coordinator passes the retained owner generation and process-use records; it cannot
call profile-wide cleanup. `ProductRuntimeGeneration`, the fixed child, and every Project runner
must receive the exact same immutable provider composition and boundary implementation.

Implement in this order:

1. Versioned capsule contracts, canonical codec, physical identity validation, and Product owner
   digest binding, with no provider dispatch.
2. The explicit invocation-store migration and append-only process-use journal, including intent
   before launch and manager-observation records; test all crash gaps and preservation of existing
   invocation/session/action bytes.
3. Exact-unit recovery and lock/cgroup verification using disposable fake systemd processes; prove
   unknown, unjournaled, replaced, and mismatched units remain untouched and fenced.
4. Wire the accepted composition into the fixed child only after stages 1-3 pass independent review.
   Keep the fake-only default until provider-specific action mediation, spending, Role, and live
   gates are separately accepted.
5. Run an installed-child restart/crash matrix across intent-before-spawn, scope-created-before-
   acknowledgement, turn-start fence, owner crash, exact stop, and fresh ClaimStart. No live model,
   account, paid use, Task submission, or external write is part of this offline evidence.

## Required acceptance evidence

- Canonical capsule encoding and digest reproducibility; missing, malformed, symlinked, replaced,
  wrong-owner, wrong-mode, or changed executable/profile/lock identities retain the fence.
- Atomic Product owner capsule-digest retention and byte-compatible existing non-Product owner
  modes; explicit migration, corruption rollback, and preservation of invocation receipts, session
  references, action journals, and historical payloads.
- Crash injection before intent commit, after intent and before spawn, after systemd creates the
  unit but before observation commit, after observation, during stop, and before fresh cgroup proof.
- Exact-unit-only stop under the pinned capsule; profile-lock holder attribution; unknown units,
  prefix-only matches, stale manager context, partial cgroup reads, and absent journal records never
  authorize cleanup or ClaimStart.
- Recovery includes `PLANNED` attempts with a persisted pre-turn session binding and quota
  observations, performs no provider re-dispatch, and completes the entire bounded Project scan
  before the next generation can claim START.
- Installed fake-only child restart tests show no provider/model/account/paid operation and make no
  claim of live provider safety or M2 completion.
