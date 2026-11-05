# Developer control and activation handoff

Date: 2026-11-05. Status: unaccepted implementation checkpoint on
`feat/developer-tool-control`, based on develop `df93d88`. Do not activate or merge this checkpoint
until the combined boundary passes independent re-review and final verification.

## Authorization and quota

The user explicitly requested command/file control and activation of the approved Developer v1.
That authorization persists. After the implementation is accepted, perform the explicit catalog
activation without asking for the same permission again. It does not authorize a real Task,
paid use, another product Role or new live model turns. The earlier 10-thread budget is exhausted.

Supported read-only developer-profile `account/rateLimits/read` at `2026-11-05T16:07:27Z` for
`/home/sr/codex-work` reported 0 percent five-hour and 43 percent weekly remaining, without a
model turn. AGENTS.md requires the active work to finish safely or checkpoint, then pause;
do not start another assignment or batch until a fresh reading exceeds 10 percent or the user
explicitly changes that policy. Never infer renewed quota from elapsed time or a reset hint.

## Implemented in the topic branch

- `core/workspace_files.py`: explicit immutable path policy, bounded UTF-8/byte access,
  no-follow directory descriptors, credential/Git/hardlink/special-file denial and atomic CAS
  writes. Default allowlists are empty. Additional Project secrets/configuration must be
  explicitly classified; these controls do not infer test quality or universal secret content.
- `core/command_sandbox.py`: fixed command ID/argv catalog, fresh sanitized read-only input,
  explicit clean environment, restricted runtime mounts, user/PID/network isolation, bounded
  pipes and awaited descendant teardown. No host workspace writes or network escalation.
- Codex profile/client/method-policy/protocol: an explicit mediated read-only mode offers only
  five fixed Harness tools and leaves the original native defaults unchanged. An offline real
  0.166.0 binary test with a fake local Responses transport proves missing native tool handlers
  reject injected calls and verifies the actual read-only thread echo. See the
  [dispatcher evidence](research/CODEX_MEDIATED_TOOLS.md).
- `core/developer_tools.py` and `state/developer_tool_bindings.py`: exact source and scoped policy
  binding, immutable policy/local authorization receipts, durable action intents, live restriction
  checks, replay protection and file/command dispatch. These require combined acceptance.
- Codex adapter/composition and internal AdapterContext: controlled opt-in binding; the default
  `role.developer` refusal remains without exact source, policy, current approval and journal.
- `roles/developer_activation.py`: explicit catalog service/CLI for the unchanged approved Role,
  idempotent stored approval, CAS/revocation checks and private owned catalog paths. It never
  creates Agents, profiles, Runtime, Tasks or model turns.

The real Harness-owned catalog has not been created or changed by this checkpoint. Its existing
root `/home/sr/.local/share/agent-harness` contains the previously provisioned profile homes only.
Do not claim the Role is active or that the application UI/Runtime uses these new controls.

## Independent evidence and rejected combined review

Earlier bounded reviews approved the file backend (25 tests), repaired command backend
(18 command plus 25 file tests and an independent detached-child/repeated-cancel probe), and
profile/protocol slice (331 affected tests, one default opt-in skip, plus one explicitly enabled
offline real-binary test). Those facts cover their reviewed states, not the entire current tip.
The activation worker reports 12 activation/passive-definition tests and touched tools passing.

The first combined review rejected four independently reproduced defects:

1. Post-replace/post-mkdir parent fsync EIO left visible mutations but produced FAILED rather
   than UNKNOWN. Mutation I/O uncertainty must survive backend normalization and broker output.
2. An exact repeated dynamic callback reused one broker result but adapter aggregation duplicated
   the ActionRecord and made final result validation fail. Retain one record in original intent
   order, refuse changed duplicate arguments and execute the effect once.
3. Revocation during awaited command snapshot preparation did not prevent later command launch.
   Recheck current restrictions and stop/cancellation after preparation, immediately before launch,
   and clean the snapshot on denial.
4. A canceled/timed-out tool callback drained a write then lost its ActionRecord. The model could
   finish with a SUCCEEDED/NONE receipt and no response actions despite an unsettled journal
   intent. Preserve the drained record or mark the session UNKNOWN, and re-evaluate after callback
   teardown before final result assembly.

All workers have frozen their source. They report all four repairs implemented. The broker/file/
binding focused suite passed 49 tests; Ruff check/format and `mypy src` passed. A focused final
adapter run passed three tests covering the actual slow-callback timeout/drain, ambiguous result
and full controlled success/review/COMPLETED path. The earlier adapter-related run of 512 passed
and one skipped predates that final cancellation repair and is not a final-tip combined result.

`mypy src tests` still reports 25 test-only errors: 23 in `tests/unit/test_developer_tools.py`
(helper/stub annotations and direct method replacement) and two in
`tests/unit/test_developer_codex_adapter.py`. Fix these before claiming required checks pass.
No complete lint/typing/full-suite/build/installed-package acceptance is claimed for this tip.

Author-reported repairs are not independent acceptance. Re-run the decisive four probes on the
final frozen source, then the affected combined checks. Full suite, distribution build and
installed-package verification have not been run for the combined implementation. The combined
review verdict remains REJECT until the repairs are independently checked.

## Resume sequence

1. Read this handoff, the current diff and the final worker verification notes; verify a fresh
   developer quota before starting work. Preserve the main checkout's unrelated untracked
   `docs/RUNTIME_DIAGNOSTIC.md`.
2. Repair the 25 remaining test typing errors, then re-review the four fixes independently,
   plus local authorization atomic claims, exact
   source/policy/revocation binding and combined lifetimes. Existing approval DECISION wire
   semantics must remain unchanged. Native `record_live_intent` idempotence is not a dispatch
   claim. Only a newly created local ALLOW receipt may start a local effect.
3. Freeze and run locked sync, Ruff lint/format, strict mypy, relevant failure-path tests and the
   full offline suite, build wheel/sdist and verify an installed package outside the checkout.
   Repeat only checks invalidated by repairs; never turn an unrun check into a passing result.
4. Once accepted, record the accepted implementation revision and activate only Developer v1 in
   an explicit Harness-owned catalog. The anticipated path is
   `/home/sr/.local/share/agent-harness/product-catalog.sqlite`; no catalog exists there yet.
   Use the reviewed explicit activation CLI with `--actor user.owner`, no provider/model turn.
5. Update README, Role status, gate/design/handoff and MASTER_PLAN consistently, then integrate
   the reviewed topic into develop. No main promotion or remote write is authorized.

Temporary detailed briefs/probes/review reports are under `/tmp/agent-harness-tools.Th9vvl/`.
The combined review is `review-combined.md`; earlier source/protocol/command decision reviews
are separate files in that directory. Keep the checked-in summary authoritative if temp files
are removed.
