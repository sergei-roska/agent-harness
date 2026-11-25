"""Identity of the Codex provider and its app-server adapter.

Constants only, so other Codex modules (adapter, quota) can share one declaration.
The Codex CLI version is not part of the identity: it is observed at initialize and recorded
for audit, never compared. CLI_IDENTITY is the neutral token written into new recovery capsules.
"""

from __future__ import annotations

from agent_harness.contracts.providers import ProviderIdentity

PROVIDER_ID = "provider.codex"
ADAPTER_ID = "adapter.codex-app-server"
ADAPTER_VERSION = "0.1.0-offline.1"
CLI_IDENTITY = "codex-cli-unpinned"

IDENTITY = ProviderIdentity(
    provider_id=PROVIDER_ID,
    adapter_id=ADAPTER_ID,
    adapter_version=ADAPTER_VERSION,
)
