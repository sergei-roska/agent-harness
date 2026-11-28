"""Owner-selected live composition: real systemd/process-use ports, owner-configured Codex."""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    verify_capsule_physical_identities,
)


def resolve_codex_binary(path: Path) -> Path:
    """Resolve an absolute, owner-configured Codex path to its real file and validate it.

    Symbolic links are followed once here (for example the stable `current` link of the
    installer); the returned path is what launches, capsules and process use record.
    """
    if not isinstance(path, Path) or not path.is_absolute():
        raise ValueError("configured Codex executable must be an absolute path")
    resolved = Path(os.path.realpath(path))
    ProductLiveCodexComposition.validate_binary(resolved)
    return resolved


class ProductLiveCodexComposition:
    """CODEX_PROCESS_BOUND_V1 with the real ports; accepts the owner-configured binary only.

    Never the default: it is selected only by the explicit live owner entry point.
    """

    _fixed_identity = "PRODUCT_LIVE_CODEX_COMPOSITION_V1"

    def validate(self, resources: Any, binding: Any | None = None) -> None:
        self._check_identity()
        resources.validate()
        resources.revalidate_provider_runtime_configuration()
        observation = resources.provider_runtime_observation
        settings = observation.settings
        expected_digest = observation.digest if binding is None else binding.provider_runtime_digest
        if settings is None or observation.digest != expected_digest:
            raise ValueError("live settings do not match the launch pin")
        self._validate_settings(settings)

    def validate_service(self, service: Any, command: Any) -> None:
        self._check_identity()
        if command.runtime_id != service._runtime_id:
            raise ValueError("live Runtime identity changed")
        observation = service._provider_runtime_loader.load()
        if observation.settings is None or observation.digest is None:
            raise ValueError("live composition requires pinned Codex settings")
        self._validate_settings(observation.settings)

    def validate_capsule(
        self,
        capsule: RecoveryCapsuleV2,
        *,
        stored_boot_id: str | None = None,
        current_boot_id: str | None = None,
    ) -> None:
        if type(capsule) is not RecoveryCapsuleV2:
            raise ValueError("live composition requires a retained V2 capsule")
        codex = next((entry for entry in capsule.executables if entry.name == "codex"), None)
        if codex is None:
            raise ValueError("live capsule has no pinned Codex executable")
        self.validate_binary(Path(codex.identity.physical.path))
        verify_capsule_physical_identities(
            capsule, stored_boot_id=stored_boot_id, current_boot_id=current_boot_id
        )

    def validate_process_use(
        self, scope: Any, argv: Sequence[str], env: Mapping[str, str], cwd: str
    ) -> None:
        context = scope.process_use_context
        if context is None:
            raise ValueError("live process-use launch has no context")
        capsule = context.capsule
        self.validate_capsule(capsule)
        codex = next(entry for entry in capsule.executables if entry.name == "codex")
        if not argv or argv[0] != codex.identity.physical.path:
            raise ValueError("live Codex argv differs from the retained capsule")
        self.validate_binary(Path(argv[0]))
        profile = next(
            (item for item in capsule.profiles if item.profile_id == scope.lock.profile_id), None
        )
        if profile is None:
            raise ValueError("live process-use profile is absent from the capsule")
        profile_root = Path(profile.lock.path).parent
        if env.get("HOME") != cwd or not Path(cwd).is_relative_to(profile_root):
            raise ValueError("live Codex profile environment is outside the profile root")

    @staticmethod
    def validate_binary(binary: Path) -> None:
        """Accept only an absolute, already-resolved path to an owned, non-writable executable."""
        if not isinstance(binary, Path) or not binary.is_absolute():
            raise ValueError("configured Codex executable must be an absolute path")
        if os.path.realpath(binary) != str(binary):
            raise ValueError("configured Codex executable path must already be resolved")
        descriptor = os.open(
            binary,
            os.O_RDONLY
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0),
        )
        try:
            info = os.fstat(descriptor)
        finally:
            os.close(descriptor)
        mode = stat.S_IMODE(info.st_mode)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or mode & (stat.S_IWGRP | stat.S_IWOTH)
            or not mode & stat.S_IXUSR
        ):
            raise ValueError("Codex executable has unexpected owner, type or mode")

    def _validate_settings(self, settings: Any) -> None:
        self.validate_binary(settings.codex_binary)

    def _check_identity(self) -> None:
        if self._fixed_identity != "PRODUCT_LIVE_CODEX_COMPOSITION_V1":
            raise ValueError("live composition identity changed")


__all__ = ["ProductLiveCodexComposition", "resolve_codex_binary"]
