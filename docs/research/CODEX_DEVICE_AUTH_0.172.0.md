# Codex device authentication source research, rust-v0.172.0

Status: static source research only. This note does not establish M2 support,
live provider behavior, successful authentication, or permission to use a
credential. No Codex process was run and no endpoint was contacted.

## Source pin and scope

Reviewed the official `openai/codex` repository tag `rust-v0.172.0`, which
resolves to commit `3d86e43b075adeba2193ec5c22ac92f55afd82e6`. Links below use
that commit, not a moving branch. Findings describe code paths and tests in the
tag only; tests were read, not run.

The CLI `codex login --device-auth` selects `run_login_with_device_code` in
[`main.rs`](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/cli/src/main.rs#L1730-L1765).
There are two paths behind this option:

- With no remote-config login requirement, the CLI runs the ChatGPT flow below.
- When loaded requirements need remote configuration, `run_interactive_login`
  signs into the configured config server and reloads config, then returns. The
  ChatGPT login closure is not called on this branch. The config-server path
  uses configured OAuth device/token URLs and the shared OAuth device client;
  see [`login.rs`](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/cli/src/login.rs#L177-L228),
  [`bundle_loader.rs`](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/cloud-config/src/bundle_loader.rs#L41-L83),
  and [`oauth/device.rs`](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/login/src/oauth/device.rs#L88-L168).

## ChatGPT device-flow requests

The default ChatGPT path builds `api_base_url` as `<issuer>/api/accounts`.
It POSTs JSON `{"client_id": ...}` to `/deviceauth/usercode`. A successful
response supplies `device_auth_id`, `user_code` (also accepts `usercode`), and
an interval. It prints `<issuer>/codex/device` and the user code to stdout,
then POSTs `device_auth_id` and `user_code` to `/deviceauth/token` at the
reported interval. HTTP 403 and 404 are treated as pending until the local
15-minute limit; other non-success statuses end the flow. The success response
contains an authorization code and PKCE challenge/verifier. Codex exchanges
these at `<issuer>/oauth/token` with redirect URI
`<issuer>/deviceauth/callback`, checks configured workspace restrictions, and
persists the returned tokens. See
[`device_code_auth.rs`](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/login/src/device_code_auth.rs#L62-L96),
[polling and prompt](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/login/src/device_code_auth.rs#L99-L163),
[orchestration and persistence](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/login/src/device_code_auth.rs#L165-L232),
and [token exchange](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/login/src/server.rs#L714-L780).

This inspected call chain performs authentication/configuration work; it does
not invoke a model, create a conversation, or call an inference endpoint. That
is a source-level observation, not proof about every side effect of the remote
service or configuration bootstrap.

## Configuration and environment inputs

The login path loads and validates Codex configuration through
`Config::load_with_cli_overrides`. The loader supports system and managed cloud
configuration, `${CODEX_HOME}/config.toml`, a selected profile file, trusted
project/tree/repository configuration, and CLI overrides. Project config can
be loaded but disabled when its directory is untrusted. The relevant sources
are [`cli/src/login.rs`](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/cli/src/login.rs#L707-L729)
and [`config/src/loader/mod.rs`](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/config/src/loader/mod.rs#L125-L147).

The `arg0` startup path loads `${CODEX_HOME}/.env` before creating the Tokio
runtime. It sets parsed keys into the process environment except names whose
uppercase form starts with `CODEX_`; other names can be set or overwritten.
This is not a general project `.env` loader. Therefore a profile home `.env`
can affect other process environment values, while it cannot set or replace
`CODEX_HOME` or other `CODEX_*` variables through this loader. See
[`arg0/src/lib.rs`](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/arg0/src/lib.rs#L130-L148)
and [the filtering implementation](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/arg0/src/lib.rs#L270-L304).
The inspected ChatGPT device-login code does not use an environment API key
as its login input; the login configuration/bootstrap path can still have
other environment-sensitive behavior outside this code path.

## Existing credentials and revocation

Before the ChatGPT device flow, `clear_existing_auth_before_login` calls
`logout_with_revoke`. Revocation is best effort: for managed ChatGPT auth it
tries the refresh token first, or the access token when no refresh token exists,
using the configured/default revoke endpoint with a 10-second timeout. The
logout operation then deletes credentials from the selected storage backend(s)
even if revocation failed; the pre-login wrapper only logs a warning and
continues. API-key auth is not remotely revoked by this routine, but is removed
from local credential storage. Thus the old local credential can be lost before
the new device flow succeeds, and a failed revoke does not prove remote
revocation. See
[`login.rs`](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/cli/src/login.rs#L129-L145)
and [`revoke.rs`](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/login/src/auth/revoke.rs#L1-L130),
plus [`logout_with_revoke`](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/login/src/auth/manager.rs#L1094-L1119).

This pre-clear applies to the ChatGPT login closure. The separate remote-config
branch first uses its configured OAuth grant and does not call that closure;
the config-server loader handles its own existing grant. Source:
[`run_interactive_login`](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/cli/src/login.rs#L240-L268)
and [`bundle_loader.rs`](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22f55afd82e6/codex-rs/cloud-config/src/bundle_loader.rs#L47-L83).

## Output, privacy, cancellation, and unresolved behavior

- The ChatGPT user code and verification URL are deliberately printed to
  stdout. The prompt says the code expires in 15 minutes and warns users to
  continue only for a login they started themselves. The `device_auth_id` and
  poll request body are not printed by this source path. A caller should still
  treat terminal output containing the user code as sensitive while it is
  valid; shell capture, terminal recording, or log collection may retain it.
- The standard OAuth device helper also exposes the URL and code in a prompt
  object, and redacts that object's `Debug` representation. The remote-config
  caller supplies `std::future::pending()` as its cancellation future, so the
  inspected call site does not provide an active cancellation signal.
- The ChatGPT custom polling function has no cancellation parameter or cleanup
  request. It waits for each HTTP request and sleeps between 403/404 responses;
  the source shows no device-authorization revoke on local interruption. The
  prompt and local timeout indicate a 15-minute window, but no live endpoint
  behavior was verified. Do not assume Ctrl+C promptly cancels the server-side
  device authorization, or that local timeout status codes have a documented
  provider meaning beyond this client's implementation.
- The implementation expects the polling interval as a string; absence defaults
  it to zero and the source does not validate a positive interval. This is an
  upstream edge case, not a tested provider behavior in this research.
- These conclusions do not establish endpoint availability, status-code
  semantics, successful revoke, token persistence on a real account, account or
  billing properties, or a live login result. No endpoint, model, quota, or
  credential operation was performed for this note.
