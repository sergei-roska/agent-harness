"""Private installed-wheel composition using real systemd process-use boundaries."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    verify_capsule_physical_identities,
)
from agent_harness.runtime.product_offline_composition import ProductOfflineComposition


class ProductSystemdFakeComposition:
    """Exact private test mode: fake AppServer, production systemd/process-use ports."""

    _fixed_identity = "PRODUCT_SYSTEMD_FAKE_COMPOSITION_V1"

    def validate(self, resources: Any, binding: Any | None = None) -> None:
        if self._fixed_identity != "PRODUCT_SYSTEMD_FAKE_COMPOSITION_V1":
            raise ValueError("systemd test composition identity changed")
        resources.validate()
        resources.revalidate_provider_runtime_configuration()
        observation = resources.provider_runtime_observation
        settings = observation.settings
        expected_digest = observation.digest if binding is None else binding.provider_runtime_digest
        if settings is None or observation.digest != expected_digest:
            raise ValueError("systemd test settings do not match the launch pin")
        self.validate_binary(settings.codex_binary)

    def validate_service(self, service: Any, command: Any) -> None:
        if command.runtime_id != service._runtime_id:
            raise ValueError("systemd test Runtime identity changed")
        observation = service._provider_runtime_loader.load()
        if observation.settings is None or observation.digest is None:
            raise ValueError("systemd test composition requires pinned Codex settings")
        self.validate_binary(observation.settings.codex_binary)

    def validate_capsule(
        self,
        capsule: RecoveryCapsuleV2,
        *,
        stored_boot_id: str | None = None,
        current_boot_id: str | None = None,
    ) -> None:
        if type(capsule) is not RecoveryCapsuleV2:
            raise ValueError("systemd test composition requires a retained V2 capsule")
        codex = next((entry for entry in capsule.executables if entry.name == "codex"), None)
        if codex is None:
            raise ValueError("systemd test capsule has no fake AppServer")
        self.validate_binary(Path(codex.identity.physical.path))
        verify_capsule_physical_identities(
            capsule, stored_boot_id=stored_boot_id, current_boot_id=current_boot_id
        )

    @staticmethod
    def validate_binary(binary: Path) -> None:
        ProductOfflineComposition.validate_binary(binary)

    def validate_process_use(self, scope: Any, argv: Any, env: Any, cwd: str) -> None:
        self.validate_capsule(scope.process_use_context.capsule)
        ProductOfflineComposition().validate_process_use(scope, argv, env, cwd)


__all__ = ["ProductSystemdFakeComposition"]
