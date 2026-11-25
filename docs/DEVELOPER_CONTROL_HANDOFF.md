# Developer control and activation handoff

Date: 2026-11-06. Status: the offline Developer command/file enforcement checkpoint on
`feat/developer-tool-control` is independently reviewed and accepted. The source implementation
is at `11d3c08`; the acceptance batch also updates tests and documentation. This accepts only the
offline mediated control boundary. M2-02 and M2 remain open.

## Accepted scope

- Workspace file service with explicit allowlists, bounded access, no-follow traversal, protected
  paths, hardlink and special-file refusal, and atomic compare-and-swap writes.
- Fixed command catalog and Linux process sandbox with a sanitized read-only input snapshot,
  clean child environment, restricted mounts, blocked network, bounded output and process draining.
- Codex 0.166.0 mediated tool configuration with only fixed Harness tools. The actual binary's
  native tools and injected calls were checked offline using a fake local Responses transport.
- Developer broker and durable tool bindings that pin exact source and policy, recheck current
  restrictions, retain intents and local authorization receipts, prevent replay, and dispatch
  only when this call created the matching authorization.
- Adapter integration that preserves native approval wire behavior, records unique actions, and
  leaves ambiguous callback effects UNKNOWN rather than claiming success.
- Explicit activation CLI for the unchanged user-approved Developer v1. This CLI has not been run
  against the product catalog; the Role is not active.

The accepted boundary covers mechanical file and command controls for this exact mediated path.
It does not judge edit quality, prove hostile code already running as the Harness OS user is
contained, or prove real account billing behavior.

M2 policy admission also requires the selected policy's exact `sha256` to match the optional digest
in its immutable configuration snapshot. Policy selection and direct broker lineage validation both
refuse missing or mismatched pins before provider handoff, workspace access, or retained binding
creation. Legacy snapshots without an explicit policy pin cannot enter mediated Developer control;
ordinary non-Developer admission is unchanged.

The existing control boundary also accepts only an explicit synchronous current-policy digest reader
keyed by Project and snapshot. The broker rechecks the exact digest alongside current Role
restrictions at its action boundaries, after command input copying and before returning cached
output. A changed, absent or unreadable digest denies dispatch/output. Cached successful, failed and
ambiguous command results are all rechecked; caller cancellation during a drained check still raises
cancellation and withholds the cached result. This is not an atomic revocation fence; a policy can
change after its final read. The private offline fixture and the pinned live composition
(MASTER_PLAN section 363) supply this reader; the Developer Role is still not activated.

The settings-backed fixture reader retains one immutable provider-settings observation and
revalidates it on each lookup. It never adopts changed or replacement settings.

New Product roots provision a fixed private `developer-tool-bindings` directory. Existing roots
observe it without creation; when present, its physical identity is part of the parent/child v5
resource pin, independently of policy grants. Private offline Developer settings from pinned
resources must use that path with exact mode `0700`. The broker rechecks the expected directory
identity after awaited catalog and grant reads at permission boundaries, including after command
input copying and before cached output. Explicit fixture paths without a resource pin retain their
previous behavior. The pinned live composition derives these settings from the same pinned
resources (MASTER_PLAN section 363); Role activation and live execution remain gated.

Developer selection and broker admission also verify the exact snapshot provenance with
`require_product_snapshot`, refusing any TEST_ONLY Role or Agent in that provenance, and pin the
Developer approval event. The current stored Role approval and profile restriction approval must
both equal that event at selection, broker setup, each live action boundary, and before cached
output. A later approval event cannot authorize a snapshot that records an earlier approval.
Approval can still change after its final check; this is not an atomic revocation fence.
Non-Developer admission is unchanged.

## Independent review and verification

The independent final review approved the repaired final-tip boundary. It confirmed direct
coverage for the four previously rejected cases: visible mutations with failed parent fsync remain
UNKNOWN; duplicate callbacks execute once and changed arguments are refused; revocation or STOP
during command snapshot preparation prevents dispatch and cleans up; and a drained canceled
callback remains ambiguous and cannot close successfully. It also traced cancellation during
local authorization to a fail-closed pre-dispatch guard. A direct timing test for that exact
cancellation window remains useful hardening, not a release blocker for this checkpoint.

Checks on the accepted source/test tip:

- `uv sync --locked`: passed.
- `uv run --locked ruff check .`: passed.
- `uv run --locked ruff format --check .`: 328 files already formatted.
- `uv run --locked mypy src tests`: passed, 219 source files.
- Focused seven-file boundary suite: 87 passed on source and 87 passed against the wheel in a
  fresh Python 3.13.12 environment. The installed test confirmed imports from the environment's
  `site-packages`, outside the source tree.
- Full offline suite: 3261 passed, 13 skipped in 900.41 seconds.
- Wheel and sdist built successfully with the exact cached hatchling 1.27.0 required by
  `pyproject.toml`. `git diff --check` passed.

The sandbox's selector loop did not process a worker callback in the ordinary pytest event loop.
For pytest runs only, the full suite used a temporary polling-loop plugin and a driver that added
source paths programmatically; it did not inject `PYTHONPATH`, `PWD` or cache variables into child
process environments. The final full run used the branch venv's Python directly, retained `uv` in
PATH, disabled pytest's repository cache, and allowed the security tests to create their real
bubblewrap and loopback fixtures. An earlier run with an unsuitable child wrapper had four
harness-related failures; each affected test passed in isolation with the final environment, and
the corrected full run passed. No production source was changed after that full run.

## Remaining gates

- Overall M2-02 is still open. The account's in-turn Spending Guard and actual billing behavior
  are not verified. The provider capability `billing.metered_controls` remains UNKNOWN, and
  METERED or UNKNOWN billing is refused.
- The Developer definition is approved, but it has not been activated in a product catalog. The
  expected path `/home/sr/.local/share/agent-harness/product-catalog.sqlite` was absent at last
  inspection. The parent directory is owned by the user with mode 0700.
- The explicit catalog activation command was rejected by the automatic approval reviewer because
  it classifies the persistent Role activation as a permission-boundary change. No catalog file
  or Role state was written. Do not retry through another path; obtain approval through the
  supported user-facing action flow.
- No new live model turn, account mutation, paid use or real Task was performed. The prior bounded
  live-turn allowance is exhausted.
- Runtime owner scheduling, Task enumeration and operator visibility; integrated M2-07/08 resume
  and switching evidence; the individually agreed Reviewer/Tester Role and workflow; M2-10 account
  UI; M2-05 release workflows; and M2-06 user review remain open. M3 remains gated on M2 exit.

The user's unrelated `docs/RUNTIME_DIAGNOSTIC.md` remains untouched. No main promotion or remote
write occurred.
