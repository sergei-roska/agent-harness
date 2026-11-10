"""Pure digests shared by configuration contracts and catalog provenance."""

from __future__ import annotations

import hashlib

from agent_harness.contracts.configuration import ConfigurationSnapshot


def snapshot_sha256(snapshot: ConfigurationSnapshot) -> str:
    """Digest the exact serialized snapshot used by existing catalog provenance."""
    return hashlib.sha256(snapshot.model_dump_json().encode("utf-8")).hexdigest()


__all__ = ["snapshot_sha256"]
