# Codex CLI read-only capability inventory

Date: 2026-11-03. Version: codex-cli 0.166.0 (`/home/sr/.local/bin/codex`). Read-only: no model turn, no login, no thread created, no auth file read.

Evidence labels: LOCAL = observed on the installed 0.166.0 binary (help, generated protocol schema, empty-home probe, binary strings).
DOC = Context7 excerpts of github.com/openai/codex source/docs (version not pinned by the excerpt; treat as secondary).
The probe used a disposable empty CODEX_HOME. The protocol schema bundle was generated offline with `codex app-server generate-json-schema --out DIR --experimental`; the subset the tests use is vendored in `tests/fixtures/codex_schema_0_166_0/`.

## Q1. Invocation surfaces

| Fact | Source | Evidence |
|---|---|---|
| Binary: /home/sr/.local/bin/codex -> /home/sr/.codex/packages/standalone/releases/0.166.0-x86_64-unknown-linux-musl/bin/codex | LOCAL | `codex --version` = codex-cli 0.166.0; symlink listing |
| Top-level subcommands include exec, review, login, logout, mcp, plugin, app-server (experimental), remote-control, sandbox, debug, resume, fork, archive, delete, queue, features, doctor, agents, exec-server | LOCAL | `codex --help` |
| Default with no subcommand is interactive TUI; prompt is positional | LOCAL | `codex --help` |
| `codex app-server` transports: stdio:// (default), unix://, ws://IP:PORT, off; ws auth modes capability-token or signed-bearer-token | LOCAL | `codex app-server --help` |
| Subcommands: daemon, proxy, generate-ts, generate-json-schema | LOCAL | `codex app-server --help` |
| Schema generation works offline: `codex app-server generate-json-schema --out DIR --experimental` produced the bundle (no network used) | LOCAL/ran | probe run; warning only about helper PATH aliases |
| TS bindings: `codex app-server generate-ts --out DIR` | LOCAL | help text, not run |
| Method inventory: ~190 client request methods (thread/*, turn/*, account/*, accountSession/*, config/*, fs/*, command/exec, process/*, mcpServer/*, plugin/*, skills/*, hooks/list, review/start, etc.); 11 server requests; ~120 server notifications | LOCAL | parsed ClientRequest/ServerRequest/ServerNotification oneOf |
| Protocol is JSON-RPC 2.0 over the transport; `initialize` (params clientInfo, optional capabilities.experimentalApi) must precede other calls, then notification `initialized` | LOCAL/ran | probe: initialize returned userAgent, codexHome, platformOs |
| Startup emits notification `remoteControl/status/changed` (status disabled, serverName, installationId) even with no auth | LOCAL/ran | probe output line 2 |
| Shared daemon: `codex agents` browses "agent sessions on the shared local app-server daemon"; `--no-daemon` runs without it; `daemon_auto_start` feature is stable=true | LOCAL | help text, `codex features list` |
| Warning on /tmp CODEX_HOME: helper PATH aliases refused under temp dir (benign) | LOCAL/ran | every command under a CODEX_HOME inside /tmp |

Key methods for the adapter (LOCAL, names from schema):
- Lifecycle: thread/start, thread/resume (threadId | history | path), thread/fork, thread/read, thread/list, thread/loaded/list, thread/archive, thread/unarchive, thread/delete, thread/unsubscribe, thread/compact/start, thread/settings/update
- Turns: turn/start, turn/steer, turn/interrupt, turn/settings/update, thread/sample (+cancel)
- Notifications: turn/started, turn/completed, item/started, item/completed, item/agentMessage/delta, thread/status/changed (ThreadStatus: notLoaded | idle | systemError | ...), thread/tokenUsage/updated, account/rateLimits/updated, account/updated, account/login/completed, error, warning, configWarning, hook/started, hook/completed

## Q2. Config isolation

| Fact | Source | Evidence |
|---|---|---|
| CODEX_HOME env selects the home; `codexHome` reported by initialize | LOCAL/ran | probe initialize result |
| `-c key=value` overrides a dotted key; value parsed as TOML, falls back to raw string | LOCAL | `codex --help` |
| `-p/--profile <name>` = layer $CODEX_HOME/<name>.config.toml on top of the base config. It is a file inside the same home, NOT a separate home | LOCAL | `codex --help` |
| `--ignore-user-config` ("Do not load $CODEX_HOME/config.toml; auth still uses CODEX_HOME") exists on `codex exec` only. Not present in `app-server --help` | LOCAL | `codex exec --help`; grep of app-server help returned nothing |
| `--ignore-rules`: do not load user or project execpolicy .rules (exec only) | LOCAL | `codex exec --help` |
| `--strict-config`: error on unrecognized config.toml fields (top-level and app-server) | LOCAL | help |
| `--enable/--disable FEATURE` = -c features.<name>=true/false | LOCAL | help |
| `codex features list` shows stage and default per feature. Relevant defaults: plugins=true, apps=true, hooks=true, plugin_sharing=true, goals=true, multi_agent=true, skill_search=true, memories=false, multi_agent_v2=false, network_proxy=experimental/false | LOCAL/ran | empty-home run |
| Config key surface in v2 Config type: analytics, approval_policy, approvals_reviewer, apps, browser_use, compact_prompt, computer_use, desktop, developer_instructions, forced_chatgpt_workspace_id, forced_login_method, instructions, model, model_provider, model_reasoning_effort, sandbox_mode, sandbox_workspace_write, service_tier, tools, web_search, and others | LOCAL | v2/ConfigReadResponse.json definitions |
| Other top-level config keys in binary: profiles, hooks, plugins, marketplaces, mcp_servers, skills, project_doc_max_bytes, project_doc_fallback_filenames, project_root_markers, log_dir, sqlite_home, cli_auth_credentials_store, mcp_oauth_credentials_store, allow_symlinked_cli_auth_credentials | LOCAL (binary strings only) | strings.txt |
| User config file: $CODEX_HOME/config.toml; managed layers: managed_config.toml, requirements.toml; packaged defaults layer | LOCAL (strings) + LOCAL schema (ConfigLayerSource: packagedDefaults, mdm, managed file, user) | ConfigLayerSource definition |
| Project config: .codex/config.toml found in project (walk-up semantics not verified); project layers cannot override project_root_markers | LOCAL (strings) + DOC | DOC: config/src/project_root_markers.rs |
| AGENTS.md discovery: find project root (nearest ancestor with a marker, default `.git`); collect AGENTS.md (or AGENTS.override.md first per dir, then fallbacks) from root down to cwd, concatenated. Never walks past root. No root found = only cwd. Empty marker list disables traversal. Untrusted projects skip AGENTS.md entirely. Byte cap project_doc_max_bytes default 32 KiB | DOC (github openai/codex agents_md.rs, config_toml.rs) + LOCAL strings (AGENTS.md, AGENTS.override.md, project_doc_max_bytes, project_root_markers) | Context7 excerpts; NOT run in probe |
| Disable switch for AGENTS.md: no dedicated switch found. Options: empty project_root_markers = [] (limits walk to cwd only, still reads cwd AGENTS.md), mark project untrusted (trust model, not verified), or run with cwd in a dir that has no AGENTS.md. Hard disable: UNKNOWN | DOC + hypothesis | - |
| Skills: discovered from $CODEX_HOME/skills, .agents/skills, .codex/skills (LOCAL strings) plus plugin skills. Disable via skills/config/write (method) and skills/extraRoots/set; no single global off switch seen | LOCAL (schema methods, strings) | ClientRequest methods |
| Hooks: hooks.json discovered; hooks gated by hook trust; `--dangerously-bypass-hook-trust` runs enabled hooks without persisted trust (DANGEROUS). hooks/list method exists. Disable switch for hooks: UNKNOWN (not verified) | LOCAL help + strings | `codex --help`; hooks.json in strings |
| MCP servers: configured via `codex mcp add/remove/list/get/login/logout`; `mcp` config layer; per-server oauth via mcp_oauth_credentials_store. Global off switch: UNKNOWN; per-server enabling not verified | LOCAL help | `codex mcp --help` |
| Plugins: `codex plugin add/list/marketplace/remove`; plugin skill/MCP/hooks surface via plugins feature (stable true). Disable: `--disable plugins` (feature flag) is the only verified switch | LOCAL help + features list | `codex plugin --help`; `features list` |
| Rules: execpolicy .rules files user+project; `--ignore-rules` (exec only) | LOCAL | exec help |
| Prompts: prompts/ directory exists in strings; not verified | LOCAL (strings) | strings |
| Memories: `memories` feature stable but default false | LOCAL | features list |

## Q3. Sandbox and approvals

| Fact | Source | Evidence |
|---|---|---|
| SandboxMode (CLI -s and thread/start `sandbox`): read-only, workspace-write, danger-full-access | LOCAL | `codex --help`; ClientRequest ThreadStartParams.sandbox -> SandboxMode enum |
| SandboxPolicy (object form, used by turn/start and config): dangerFullAccess; readOnly{networkAccess}; externalSandbox{networkAccess: restricted|enabled}; workspaceWrite{writableRoots[], networkAccess (default false), excludeTmpdirEnvVar, excludeSlashTmp} | LOCAL | ClientRequest definitions SandboxPolicy |
| thread/start and thread/resume accept `sandbox` (SandboxMode) and `permissions` (named profile id). They are mutually exclusive: "Cannot be combined with sandbox" | LOCAL | ThreadStartParams.permissions description |
| `--add-dir` adds writable dirs; `--worktree` runs in a managed git worktree | LOCAL | `codex --help` |
| AskForApproval: "untrusted" | "on-request" | "never" | {granular:{mcp_elicitations, rules, sandbox_approval, request_permissions, skill_approval}} | LOCAL | AskForApproval definition; CLI -a help |
| ApprovalsReviewer: user (default) | auto_review | guardian_subagent (legacy). auto_review spawns a reviewing subagent (model cost; not verified) | LOCAL | ApprovalsReviewer definition |
| `--approve-for-me` routes approvals through automatic review using workspace-write sandbox | LOCAL | `codex --help` |
| `--dangerously-bypass-approvals-and-sandbox` disables sandbox and prompts. Must never be used by the Harness | LOCAL | help |
| Server->client approval requests (JSON-RPC requests, client must answer): item/commandExecution/requestApproval (CommandExecutionRequestApprovalParams: threadId, turnId, itemId, approvalId?, command, cwd?, commandActions, availableDecisions[], additionalPermissions?), item/fileChange/requestApproval (itemId, threadId, turnId, reason?, grantRoot?), item/permissions/requestApproval (permissions: RequestPermissionProfile, cwd, reason, scope), item/tool/requestUserInput, mcpServer/elicitation/request, item/tool/call (dynamic tools), applyPatchApproval and execCommandApproval (legacy), account/chatgptAuthTokens/refresh, attestation/generate, currentTime/read | LOCAL | ServerRequest.json; v2 Params files |
| Command approval response: {decision} where decision is one of accept, acceptForSession, acceptWithExecpolicyAmendment{execpolicy_amendment[]}, plus other variants (decline/cancel not expanded; see CommandExecutionApprovalDecision in ServerRequest/v2 schema) | LOCAL partial | CommandExecutionRequestApprovalResponse |
| serverRequest/resolved notification confirms a pending request was answered | LOCAL | ServerNotification list |
| Network control: readOnly/workspaceWrite have networkAccess bool (default false); externalSandbox networkAccess restricted|enabled; env CODEX_SANDBOX_NETWORK_DISABLED is set for child commands | LOCAL | SandboxPolicy; strings |
| Linux sandbox: `codex sandbox` runs commands under the Codex Linux sandbox (help only, not run) | LOCAL | `codex sandbox --help` |
| Feature `network_proxy` is experimental and off by default | LOCAL | features list |

## Q4. Sessions and resume

| Fact | Source | Evidence |
|---|---|---|
| Thread persistence lives under CODEX_HOME: sessions/ and archived_sessions/ rollout files (rollout-*), state_5.sqlite, logs_2.sqlite, history paths. Exact layout NOT verified (no thread created) | LOCAL (binary strings) | strings.txt: sessions/, archived_sessions, rollout-, state_5.sqlite, logs_2.sqlite |
| CODEX_SQLITE_HOME env and sqlite_home config key can relocate SQLite state | LOCAL (strings) | strings.txt |
| thread/resume: three forms (threadId loads from disk; history instantiates from memory; path loads a rollout file). Precedence for non-running threads: history > non-empty path > threadId. Prefer threadId. Param excludeTurns, initialTurnsPage | LOCAL | ThreadResumeParams description |
| thread/fork: by threadId or path; beforeTurnId; attachToSource (hidden attached thread) | LOCAL | ThreadForkParams |
| thread/list: filters archived, attachedToThreadId, ancestor/parent ids; paged with cursor; sortDirection | LOCAL | ThreadListParams / ThreadListResponse |
| CLI: `codex resume [SESSION_ID]` (UUID or name, --last), `codex fork`, `codex archive`, `codex delete`, `codex queue --thread` (queue a message for an existing session) | LOCAL | help texts |
| Resume-by-id under a given CODEX_HOME: expected to work because the store is inside CODEX_HOME; NOT verified (needs a thread) | hypothesis | - |
| Active-thread status: thread/status/changed (notLoaded, idle, systemError, ...). Running threads are rejoined by threadId on resume | LOCAL | ThreadStatus; ThreadResumeParams description |
| Session names: sessions addressable by name as well as UUID | LOCAL | help |

## Q5. Account and quota (probe against EMPTY CODEX_HOME, ran)

| Fact | Source | Evidence |
|---|---|---|
| account/read response with no auth: {"account": null, "requiresOpenaiAuth": true, "workspaceRouting": null} | LOCAL/ran | probe id 2 |
| account/rateLimits/read with no auth: JSON-RPC error code -32600, message "codex account authentication required to read rate limits" (no quota data) | LOCAL/ran | probe id 3 |
| accountSession/list with no auth: {"activeSessionId": null, "sessions": []} | LOCAL/ran | probe id 4 |
| Account union (when logged in): apiKey | chatgpt{email, planType, workspaceName} | amazonBedrock | gcp | LOCAL | GetAccountResponse schema |
| PlanType enum: free, go, plus, pro, prolite, promax, team, business, enterprise, edu, ..., unknown | LOCAL | schema |
| account/rateLimits/read params: excludeResetCreditDetails (bool), supportsLunaReserve (bool) | LOCAL | GetAccountRateLimitsParams |
| GetAccountRateLimitsResponse: rateLimits (RateLimitSnapshot, required), rateLimitsByLimitId (map keyed by limit_id, e.g. "codex"), accountId, ordinaryUsageAllowed (bool|null; "clients must not infer recovery from percentages or reset times"), rateLimitResetCredits {availableCount, credits[] | null}, rateLimitUpsell (opaque banner) | LOCAL | GetAccountRateLimitsResponse |
| RateLimitSnapshot: limitId, limitName, planType, primary and secondary (RateLimitWindow), credits (CreditsSnapshot), individualLimit (SpendControlLimitSnapshot: limit, used, remainingPercent, resetsAt), rateLimitReachedType (rate_limit_reached | workspace_owner_credits_depleted | workspace_member_credits_depleted | workspace_owner_usage_limit_reached | workspace_member_usage_limit_reached), spendControlReached (bool|null), normalModelSlug | LOCAL | RateLimitSnapshot |
| RateLimitWindow: usedPercent (int, required), windowDurationMins (int|null), resetsAt (unix seconds|null). No explicit "window name"; the window is identified by windowDurationMins and primary vs secondary | LOCAL | RateLimitWindow |
| CreditsSnapshot: hasCredits (bool), unlimited (bool), balance (string|null) | LOCAL | CreditsSnapshot |
| Sparse push: account/rateLimits/updated carries {rateLimits: RateLimitSnapshot}; docs say merge into last read snapshot, do not clear on absent nullable fields | LOCAL | AccountRateLimitsUpdatedNotification description |
| Token usage: account/usage/read (GetAccountTokenUsageParams: optional threadId) and thread/tokenUsage/updated notification | LOCAL | schema |
| Reset credits: account/rateLimitResetCredit/consume REDEEMS a reset credit (creditId optional, idempotencyKey required). This is a state-changing, quota-affecting write. Must NEVER be called by the Harness probe or observer | LOCAL | ClientRequest method + params |
| Read-only observation methods safe per brief: account/read, account/rateLimits/read, account/usage/read, accountSession/list. Note account/rateLimits/read and account/usage/read may trigger backend calls when logged in; read-only per method names, but treat as network calls needing their own authorization | LOCAL + hypothesis | method names; brief rules |

## Q6. Auth provisioning

| Fact | Source | Evidence |
|---|---|---|
| Login CLI: `codex login` (browser/ChatGPT by default), `codex login --with-api-key` (API key from stdin), `codex login --with-access-token` (token from stdin), `codex login status`, `codex logout` | LOCAL | `codex login --help`, `codex logout --help` |
| Device-code flow: LoginAccountParams type chatgptDeviceCode; browser: chatgpt (with codexStreamlinedLogin, useHostedLoginSuccessPage) | LOCAL | LoginAccountParams oneOf |
| API key login via RPC: account/login/start {type: apiKey, apiKey}. Cancel: account/login/cancel {loginId}. Completion: account/login/completed notification | LOCAL | ClientRequest + ServerNotification |
| Token login via RPC: chatgptAuthTokens (marked UNSTABLE, internal) and bedrock/gcp setup methods | LOCAL | LoginAccountParams oneOf |
| Empty home status: `codex login status` printed "Not logged in", exit 0 | LOCAL/ran | probe |
| Storage mode: cli_auth_credentials_store = file (DEFAULT, $CODEX_HOME/auth.json) | keyring (fails if no keyring) | auto (keyring, fallback file) | ephemeral (memory only) | DOC (Context7 types.rs / storage.rs); LOCAL strings show keyring and auth.json | - |
| Keyring entries are namespaced by a key = "cli|" + first 16 hex of SHA-256 of canonicalized CODEX_HOME. Distinct homes therefore get distinct keyring entries | DOC | Context7 storage.rs compute_store_key |
| In local dev builds (version 0.0.0), keyring and auto are force-resolved to file. Release 0.166.0 passes configured mode through (not verified by running) | DOC | Context7 config/mod.rs |
| Provider credentials env: OPENAI_API_KEY, CODEX_API_KEY, CODEX_ACCESS_TOKEN, CODEX_AUTH* present in binary; whether they are read at startup is not verified | LOCAL (strings) | strings.txt |
| Forced login: forced_login_method and forced_chatgpt_workspace_id config keys | LOCAL | ConfigReadResponse Config keys |
| MCP OAuth tokens: mcp_oauth_credentials_store (keyring/file) | LOCAL (strings) | strings.txt |

## Q7. Billing-relevant surface

| Fact | Source | Evidence |
|---|---|---|
| Account kinds distinguish API-key billing (apiKey) from ChatGPT plan (chatgpt with planType) and cloud-provider accounts (amazonBedrock, gcp) | LOCAL | GetAccountResponse |
| Credits: CreditsSnapshot.hasCredits / unlimited / balance (string). Balance is opaque string; no currency | LOCAL | CreditsSnapshot |
| Spend control: SpendControlLimitSnapshot per individual limit, with remainingPercent and resetsAt; spendControlReached flag | LOCAL | RateLimitSnapshot |
| Luna Reserve: supportsLunaReserve param lets backend "record experiment exposure after ordinary usage is blocked" for eligible users. Behavior and billing impact NOT verified. Harness should send false explicitly unless a decision says otherwise | LOCAL (description) | GetAccountRateLimitsParams |
| Reset credits can be redeemed (account/rateLimitResetCredit/consume). Treat as a paid-or-quota-changing action: never automatic | LOCAL | ClientRequest + params |
| Fallback model: thread/start allowProviderModelFallback lets a provider with a static catalog replace an unavailable model with its default. Must be false for the Harness pin policy (unverified billing impact) | LOCAL | ThreadStartParams description |
| Sending a prompt, auto-review (ApprovalsReviewer auto_review, --approve-for-me) and review/start consume model usage | hypothesis from names | - |
| Analytics off by default for app-server; config [analytics] enabled | LOCAL | `codex app-server --help` |
| Web search: `--search` enables live web search; web_search config; web_search_request / web_search_cached deprecated | LOCAL | help, features list |

## Open uncertainties (need a model turn, a login, or an authorized probe)

1. Whether AGENTS.md from a parent directory is loaded in practice and whether a dedicated off switch exists (only DOC evidence; no `codex debug prompt-input` run).
2. Exact session directory layout and whether thread/resume by threadId works under a copied CODEX_HOME (needs a thread).
3. Whether hooks, skills, plugins, MCP servers can each be fully disabled by config alone; only the plugins feature flag is verified as a switch.
4. Exact list of approval decision variants beyond accept/acceptForSession/acceptWithExecpolicyAmendment.
5. Whether a non-empty account/rateLimits/read for an authenticated ChatGPT account returns windows with windowDurationMins 300 and 10080; not observable without login.
6. Whether app-server honours CODEX_API_KEY/OPENAI_API_KEY over file auth; not verified.
7. Whether cli_auth_credentials_store=keyring is actually usable on this host (no keyring probe run).
8. Whether `codex debug prompt-input` or `codex doctor` make network calls (not run to respect the no-network rule).
9. Whether any read-only RPC performs backend calls when logged in (account/rateLimits/read, account/usage/read); treat as needing separate authorization.
