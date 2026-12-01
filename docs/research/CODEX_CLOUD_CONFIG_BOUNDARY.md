# Codex cloud configuration boundary

Status: source research, not a live verification or M2 acceptance. Reviewed
`openai/codex` tag `rust-v0.172.0`, commit
`3d86e43b075adeba2193ec5c22ac92f55afd82e6`, against Harness baseline
`2a330bb`. No credential file, authentication endpoint, provider process or model
turn was accessed for this research. The running binary's identity and behavior
are not established by this source pin.

## Startup and refresh

The pinned AppServer loads bootstrap configuration, constructs an auth manager,
installs the managed cloud loader and loads configuration before it is ready; see
[AppServer startup](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/app-server/src/lib.rs#L527-L546)
and [config manager](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/app-server/src/config_manager.rs#L406-L419).
The ChatGPT cloud source selects business-like, education-like, enterprise and
science-like account plans, checking eligibility before startup cache access and
again on refresh. Local requirements can select a separate config server; see
[account selection](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/cloud-config/src/chatgpt.rs#L18-L43)
and [loader construction](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/cloud-config/src/bundle_loader.rs#L78-L105).
The AppServer's managed-config disable environment switch is compiled only for
debug builds; no supported release switch was found in the inspected path
([source](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/app-server/src/main.rs#L138-L147)).
Masking `/etc/codex` would not suppress account-managed cloud bundles.

## Network boundary

For the default ChatGPT backend, the configuration request uses the
`/backend-api/wham/config/bundle` path, while the Codex model base is
`https://chatgpt.com/backend-api/codex` ([bundle paths](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/backend-client/src/client.rs#L649-L669),
[model base](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/model-provider-info/src/lib.rs#L76-L79)).
IP, DNS, port or SNI filtering cannot distinguish encrypted paths on this shared
origin; an ordinary HTTPS CONNECT proxy also sees the host rather than the path.
TLS interception would introduce a credential-sensitive boundary that Harness
does not implement or establish as safe.

Blocking requests would not establish suppression: the loader consults an
identity-matched cache before the network, and a refresh error may preserve the
previous successful bundle ([startup](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/cloud-config/src/service.rs#L174-L193),
[refresh](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/cloud-config/src/service.rs#L469-L487)).
On a cache miss, request failure returns an error; the strict startup path does
not establish that managed accounts can continue safely without policy. Custom
config-server routing and future versions may use different endpoints.

## Pre-start account classification

Harness eligibility records retain an auth-file identity and eligibility state,
not a plan classification ([store](../../src/agent_harness/providers/codex/credential_store.py)).
The existing verifier starts an AppServer before its `account/read` observation
([verifier](../../src/agent_harness/providers/codex/credential_verifier.py)).
The billing classification is for spending and is not proof that the account is
outside every managed-plan category. Own-child credential refresh can rebind
eligibility after file and account checks without a pre-refresh plan guard
([eligibility](../../src/agent_harness/providers/codex/credential_eligibility.py)).

The pinned Codex source derives its ChatGPT plan from the selected ID-token
claim ([manager](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/login/src/auth/manager.rs#L705-L723));
the inspected payload decoder does not verify a signature
([decoder](https://github.com/openai/codex/blob/3d86e43b075adeba2193ec5c22ac92f55afd82e6/codex-rs/login/src/token_data.rs#L131-L140)).
This explains routing in that source version, not a fresh independent entitlement
attestation. A historical observation or locally decoded claim cannot prove the
account state across a future refresh.

The current supported provisioning path therefore does not establish a
pre-start and through-refresh nonmanaged-plan boundary. A viable solution needs
supported, account-bound pre-start evidence and an enforceable refresh boundary,
or a provider-supported equivalent. Until established, managed and unknown
cases cannot be claimed isolated. The separate
[local configuration mask proposal](../CODEX_LOCAL_CONFIG_MASK_DESIGN.md) does
not resolve this cloud boundary.
