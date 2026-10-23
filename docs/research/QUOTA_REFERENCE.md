# Quota and Account Reference Evidence

Status: source inspection only, performed during preparation on 2026-10-23. No old application code was executed, no accounts were changed, no credentials were read, and no provider/model request was made. No source code or architecture was copied.

## 1. Reference boundary

The user supplied the sibling `codex-agent-control-plane` project as an earlier experiment that clarified requirements. It is a source for specific observations, not an implementation template. Its tests and UI do not establish current provider behavior or remaining account limits. Any mechanism used by the new Harness needs fresh independent verification.

## 2. Findings from the earlier experiment

Paths below are relative to that sibling repository, not files in the new Harness.

| Observation | Read evidence | Limit of the evidence |
| --- | --- | --- |
| Account/limit refresh routes use App Server `account/rateLimits/read` and `account/read`, with per-profile caches | `src/launcher-app.js:640`, `src/codex-app-server.js:571`, `src/codex-app-server.js:793` | Candidate read-only snapshot methods; not executed or independently validated in this preparation |
| The explicit handshake starts a model turn and then rereads limits | `src/launcher-app.js:736`, `src/codex-app-server.js:802` | It is not an ordinary refresh and may consume quota; exact cost or window effect is not established |
| Reset values are parsed as future hints, while switching uses explicit allowance/reached fields | `src/budget-watcher.js:11`, `src/budget-watcher.js:28`, `src/budget-watcher.js:52` | A displayed reset time does not prove restored availability; field support and semantics require current evidence |
| Switching changes the active underlying server only when idle | `src/app-server-switch.js:5`, `src/budget-watcher.js:131` | A property of that wrapper; not proof that switching in-flight work or sessions is safe |
| Account homes link shared default native configuration, instructions, hooks and rules | `src/account-profiles.js:30`, `src/account-profiles.js:68` | Conflicts with the new Harness isolation requirement; this design must not be carried forward |
| Tests check mock RPC shapes and supplied UI reset values | `test/codex-app-server.test.js:591`, `test/launcher-handshake-ui.test.js:84` | Mock/rendering evidence, not live quota semantics or proof of a free handshake |

## 3. Consequences for independent feasibility work

- Separate quota observation from an explicit model probe in API contracts and UI.
- Record provider/version, observation source/time, freshness, optional reset hint, and explicit allowance evidence where supported.
- A passed reset timestamp should trigger a supported fresh availability check, not unconditional resume.
- Do not assume two logical profiles have distinct quota or infer that a model turn resets a window.
- Verify supported per-profile authentication and process isolation without shared native-home configuration.
- Do not treat the user's pasted percentages or cached UI as a current five-hour/weekly budget check for agent escalation.

These findings narrow the questions for M0. They do not resolve provider compatibility, billing, isolation, polling intervals or switching contracts.
