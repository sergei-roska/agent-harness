# Runtime lifecycle contracts

Status: M1-05a pure data contracts. These models define bounded, cross-field-consistent
observations for a future local Runtime owner and START/STOP commands. They do not implement a
Runtime process, journal, lock, transition engine, command handler or task integration.

## Public API

`agent_harness.contracts` exports `RuntimeGeneration`, `RuntimeOwnerToken`, `RuntimeState`,
`RuntimeCommandOperation`, `RuntimeCommandOutcome`, `LocalProcessIdentity`,
`RuntimeOwnerIdentity`, `RuntimeOwnerRecord`, `RuntimeCommand` and `RuntimeCommandRecord`.
Every model is a frozen schema-version-1 `ContractModel` that forbids extra fields and validates
supported Python and JSON inputs.

## Fields and validation

- `RuntimeGeneration` is a strict integer from 0 through 2**63 - 1. Zero is reserved for a
  never-owned START target. Owner identities require a positive generation.
- `RuntimeOwnerToken` is exactly 64 lowercase hexadecimal characters. A future coordinator
  generates it unpredictably; this schema does not generate or authenticate it.
- `LocalProcessIdentity` contains a canonical lowercase hyphenated UUID `boot_id`, strict `pid`
  from 1 through 2**31 - 1, and strict `start_time_ticks` from 0 through 2**63 - 1. These are
  caller-supplied observations, not process discovery or signalling authority.
- `RuntimeOwnerIdentity` contains an `OpaqueId` `runtime_id`, positive bounded `generation` and
  `owner_token`.
- `RuntimeOwnerRecord` contains `identity`, `process`, `state`, `created_at`, `updated_at`, optional
  `finished_at` and optional `reason`. States are STARTING, RUNNING, STOPPING, RECOVERY_REQUIRED,
  STOPPED and FAILED. Timestamps are aware and normalized to UTC. `created_at` cannot follow
  `updated_at`; STOPPED and FAILED require `finished_at` between those timestamps, while other
  states forbid it. FAILED and RECOVERY_REQUIRED require a reason.
- `RuntimeCommand` contains `command_id`, `runtime_id`, `actor_ref`, `operation`,
  `target_generation`, `requested_at` and `deadline`. The three IDs use `OpaqueId`; operations are
  START and STOP. Deadline must follow the request by no more than 86400 seconds. STOP requires a
  positive target; START must leave room to represent target + 1. Past deadlines remain valid
  history and are not read against a clock.
- `RuntimeCommandRecord` contains the exact `command`, `outcome`, optional `acknowledged_by`,
  `runtime_state`, `acknowledged_at` and `reason`. Outcomes are PENDING, SUCCEEDED, REJECTED,
  FAILED and UNKNOWN. PENDING has no decision fields. Other outcomes require an acknowledgment
  timestamp no earlier than the request; REJECTED, FAILED and UNKNOWN require a reason. Owner
  identity and state occur together and bind the Runtime and expected generation. SUCCEEDED also
  requires RUNNING for START or STOPPED for STOP. FAILED and UNKNOWN cannot claim that operation's
  successful state. REJECTED has no owner identity or state.

Reasons are strict strings from 1 through 1024 characters and cannot be whitespace-only. Unicode
reason text is preserved. Timestamps describe supplied facts and may be later than a command
deadline; a late observation does not authorize an operation after its deadline.

## Limits

Validation establishes only data coherence. A token, process identity, PID, generation, state or
acknowledgment is not proof of current lock ownership, process liveness, authority, transition
eligibility or successful execution. Models do not discover environment, inspect `/proc`, read a
clock, generate identifiers, signal processes, persist records or validate external effects.
Revalidate untrusted input at future state and operation boundaries. Trusted Pydantic
`model_copy` and `model_construct` escape hatches are not external-data validation. The journal,
owner coordinator, lock and command lifecycle belong to later M1-05 slices.
