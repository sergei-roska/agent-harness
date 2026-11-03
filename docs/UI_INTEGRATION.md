# M1 UI integration

Status: implementation candidate on `feat/m1-ui-integration`. The UI calls the source-reviewed fixture API and contains no project, Task, result, Runtime or quota fixtures. This work is not M1 acceptance; the actual installed owner path and final cancellation/restart/scenario dependencies remain separate gates.

## Connected behavior

- The shell keeps project selection, light/dark theme and hash navigation. Project drafts are keyed by Project ID and kept in browser storage. A restored draft keeps the saved revision it was based on, and a save sends that base revision as its compare-and-set expectation, so a save after another writer changed the Project is refused as stale. A stale revision response leaves the draft visible; the operator can explicitly reload the current saved revision before saving again. A stored draft without a valid base revision is not restored.
- Preview requests always include the saved revision. The API-returned revision is checked before showing its seven context layers and preflight checks. Preview text, Task goal, results and report fields are inserted as text nodes.
- Task submission uses the selected Project revision and an opaque client request ID derived once per exact form payload. A timeout or connection failure leaves the form unchanged; retrying the same payload reuses its ID. The API remains authoritative for replay, conflicts and enabled scenarios.
- Task list and detail calls are scoped to the selected Project. Status categories, caller observation claims, audit support, verified result bytes and evaluation data are shown separately. Result and evaluation sections say "verified" only when the API response sets `verified` to `true`; otherwise they show an unverified state with the API's message. The UI runs at most one poll at a time and arms the next poll only after the previous read completes. It does not infer an empty list or terminal state from a failed read.
- Cancellation sends the API's required JSON write header and empty JSON body. The response's durable cancellation outcome is rendered distinctly, including REQUESTED, NOT_DISPATCHED, CANCELLED, FINISHED_FIRST and UNRESOLVED. A cancel response is applied only while the same Project and Task are still selected on the detail route; a late response for another Project or Task is discarded. The cancel control is disabled when the API reports cancellation unavailable (`cancellation_read` UNAVAILABLE, HTTP 501 or error code `cancellation_unavailable`), and that state persists for the page session.
- Runtime controls call only the server-built start/stop endpoints. A PENDING response remains pending until a later read confirms a state. A failed Runtime read, or a command whose outcome is unknown, clears the previous Runtime state: Start and Stop are disabled and the failure is shown. Only the newest Runtime read or command result updates the state. Command conflicts remain explicit.

## API and security boundary

All requests are same-origin relative paths under `/api/v1/`. Non-GET requests send `Content-Type: application/json` and exactly the `X-Agent-Harness: 1` application header required by `ApiProtectionMiddleware`; the browser supplies the matching loopback Host, Origin and fetch-site headers. The client does not add CORS, remote assets, account quota estimates, provider commands, tokens or raw local paths.

The implementation is based on [Fixture Application API](FIXTURE_APPLICATION_API.md) and the current `fixture_api.py`, `fixture_service.py` and `fixture_status.py` source. Supported project edits use POST revision CAS. The preview endpoint takes an explicit revision. The task detail endpoint is project-scoped and reads verified result/evaluation fields. Only scenarios returned by `/status` are offered.

## Verification boundary

The focused shell tests verify served assets and source-level safety contracts. Browser interaction checks may use scratch Playwright route mocks for lifecycle/error branches; these do not establish backend behavior or M1 acceptance. Do not run a configured fixture-owner execution until the lead confirms reviewed R/F1/F2/core integration. Final M1 acceptance still requires the installed-package UI path and the acceptance cases in [M1 remaining design](M1_REMAINING_DESIGN.md#acceptance).
