"""Pinned identity of the Codex provider and its app-server adapter.

Constants only, so other Codex modules (adapter, quota) can share one declaration.
PROVIDER_VERSION is the codex-cli version whose generated protocol schema the Harness
code was written against; the adapter refuses any other CLI version.
"""

from __future__ import annotations

from agent_harness.contracts.providers import ProviderIdentity

PROVIDER_ID = "provider.codex"
ADAPTER_ID = "adapter.codex-app-server"
ADAPTER_VERSION = "0.1.0-offline.1"
PROVIDER_VERSION = "0.166.0"

IDENTITY = ProviderIdentity(
    provider_id=PROVIDER_ID,
    adapter_id=ADAPTER_ID,
    adapter_version=ADAPTER_VERSION,
    provider_version=PROVIDER_VERSION,
)
