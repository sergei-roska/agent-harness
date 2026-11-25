"""Generation-scoped offline Product Runtime dispatch and STOP fence."""

from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import stat
import threading
import uuid
from collections.abc import Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, cast

from agent_harness.contracts import AccountProfile
from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.core.developer_tools import DeveloperPolicyGrantReader
from agent_harness.core.product_dispatch import GenerationDispatchHandoff
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import (
    ProcessBoundary,
    ProcessBoundaryContext,
    ProcessBoundaryProofConsumerV2,
    ProcessBoundaryProofV2,
    ProcessBoundaryRequest,
    ProcessBoundaryV2,
)
from agent_harness.providers import FakeProviderAdapter
from agent_harness.providers.codex.client import (
    ExternalAppServerJoinReceipt,
    LaunchSpec,
    external_session_join_receipt_matches,
)
from agent_harness.providers.codex.developer import DeveloperControlSettings
from agent_harness.providers.codex.launch import ProfileLock, ScopeLaunch
from agent_harness.providers.codex.manager_context import (
    ManagerAnchorSnapshot,
    PrelaunchManagerRoot,
    prelaunch_manager_root,
    same_retained_manager_identity,
)
from agent_harness.providers.codex.process_supervisor import ProcessScopeSupervisor
from agent_harness.providers.codex.process_use import (
    TaskAttemptProcessUseIntentV2,
    decode_observed_process_use_v2,
    decode_process_use_intent_v2,
)
from agent_harness.providers.codex.process_use_launch import (
    new_quota_launch_context,
    new_task_launch_context,
)
from agent_harness.providers.codex.process_use_recovery import (
    ProcessUseRecoverySession,
    _read_generation_records,
    recover_profile_process_use_session,
)
from agent_harness.providers.codex.profile_home import (
    CodexProfileLayout,
    build_app_server_argv,
    build_child_environment,
    verify_home_integrity,
)
from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    capsule_sha256,
    load_recovery_capsule,
    verify_capsule_physical_identities,
)
from agent_harness.providers.codex.runner import (
    CodexRunnerComposition,
    CodexRunnerSettings,
    compose_codex_runner,
)
from agent_harness.runtime.local import LocalOwnerLock, read_current_process_identity
from agent_harness.runtime.product_owner_operation import (
    LaunchHandler,
    OwnerOperationLaunchEvidence,
    ProductOwnerOperationCoordinator,
    ProductOwnerOperationError,
    ProductOwnerOperationPins,
    ProductOwnerOperationPinSet,
    ResolutionHandler,
    _OwnerOperationBinding,
)
from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate
from agent_harness.runtime.product_process_use_pump import LaunchRequest
from agent_harness.runtime.product_process_use_requests import (
    ProcessUseLaunchPlacement,
    ProcessUseResolutionRequest,
    ProcessUseTerminalReply,
    QuotaProcessUseLaunchRequest,
    TaskProcessUseLaunchRequest,
)
from agent_harness.runtime.product_resources import (
    ProductManifestError,
    ProductProviderRuntimeConfigurationError,
    ProductProviderRuntimePolicyGrantReader,
    ProductRuntimeResources,
    _fake_quota_observer,
)
from agent_harness.runtime.product_scheduler import ProductProjectBinding
from agent_harness.state.product_catalog import ProductCatalog
from agent_harness.state.runtime_control import (
    BeginStop,
    RequireRecovery,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
)


class ProductRuntimeGenerationError(Exception):
    """The current Product Runtime generation is fenced or cannot stop safely."""


def _current_account_profile(
    resources: ProductRuntimeResources, profile_id: str
) -> AccountProfile | None:
    record = resources.catalog.get_profile(profile_id)
    return None if record is None else record.profile


def _current_account_hash(resources: ProductRuntimeResources, profile_id: str) -> str | None:
    record = resources.catalog.get_profile(profile_id)
    return None if record is None else record.account_id_sha256


def _offline_developer_control_settings(
    offline_composition: object,
    catalog: ProductCatalog,
    resources: ProductRuntimeResources | None = None,
) -> DeveloperControlSettings | None:
    """Return Developer controls only for the private fake composition (None otherwise)."""
    from agent_harness.runtime.product_offline_composition import ProductOfflineComposition

    if type(offline_composition) is not ProductOfflineComposition:
        return None
    if offline_composition._use_product_resource_developer_controls:
        if resources is None:
            raise ProductRuntimeGenerationError(
                "resource-backed Developer controls require pinned Product resources"
            )
        return _product_resource_developer_control_settings(resources)
    expected_identity = None if resources is None else resources.developer_binding_root_identity
    if expected_identity is not None and offline_composition._developer_policies:
        assert resources is not None
        if offline_composition._developer_binding_root != resources.paths.developer_tool_bindings:
            raise ProductRuntimeGenerationError(
                "Developer binding root differs from the fixed launch-pinned directory"
            )
    return offline_composition._developer_control_settings(
        catalog,
        expected_binding_root_identity=expected_identity,
    )


def _product_resource_developer_control_settings(
    resources: ProductRuntimeResources,
) -> DeveloperControlSettings | None:
    """Build private offline Developer settings from one pinned Product resource set."""

    def revalidate() -> None:
        try:
            resources.validate()
        except Exception as error:
            raise ProductRuntimeGenerationError(
                "Product Developer settings or ledger pin changed"
            ) from error

    revalidate()
    observation = resources.provider_runtime_observation
    provider_settings = observation.settings
    binding_identity = resources.developer_binding_root_identity
    if provider_settings is None or binding_identity is None:
        revalidate()
        return None
    project_ids = {binding.project_id for binding in resources.bindings}
    policies = tuple(
        policy
        for policy in provider_settings.developer_policies
        if policy.project_id in project_ids
    )
    if not policies:
        revalidate()
        return None
    settings = DeveloperControlSettings(
        catalog=resources.catalog,
        binding_root=resources.paths.developer_tool_bindings,
        policies=policies,
        grant_reader=ProductProviderRuntimePolicyGrantReader(
            resources.provider_runtime_loader,
            resources.provider_runtime_observation,
            frozenset((policy.project_id, policy.snapshot_id) for policy in policies),
        ),
        expected_binding_root_identity=binding_identity,
    )
    revalidate()
    return settings


@dataclass(frozen=True, slots=True)
class _LedgerCheckedGrantReader:
    """Refuse a live Developer grant read when the fixed ledger directory identity changed."""

    resources: ProductRuntimeResources
    reader: DeveloperPolicyGrantReader

    def current_policy_sha256(self, project_id: str, snapshot_id: str) -> str | None:
        self.resources.validate_storage()
        return self.reader.current_policy_sha256(project_id, snapshot_id)


def _owner_developer_control_settings(
    offline_composition: object,
    resources: ProductRuntimeResources,
) -> DeveloperControlSettings | None:
    """Live composition derives Developer controls from pinned resources; offline is unchanged."""
    from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition

    if type(offline_composition) is not ProductLiveCodexComposition:
        return _offline_developer_control_settings(
            offline_composition, resources.catalog, resources
        )
    settings = _product_resource_developer_control_settings(resources)
    if settings is None:
        return None
    return replace(
        settings,
        grant_reader=_LedgerCheckedGrantReader(resources, settings.grant_reader),
    )


def _resolve_owner_profile_pin(
    pins: ProductOwnerOperationPinSet, profile_id: str
) -> ProductOwnerOperationPins:
    matches = [entry[2] for entry in pins.entries if entry[1] == profile_id]
    if not matches or any(item != matches[0] for item in matches[1:]):
        raise ProductRuntimeGenerationError("owner profile pin is missing or ambiguous")
    return matches[0]


def _environment_dict(value: Mapping[str, str] | Sequence[Sequence[str]]) -> dict[str, str]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, Sequence) and all(
        isinstance(pair, Sequence)
        and not isinstance(pair, (str, bytes))
        and len(pair) == 2
        and all(type(item) is str for item in pair)
        for pair in value
    ):
        environment = dict((pair[0], pair[1]) for pair in value)
        if len(environment) == len(value):
            return environment
    raise ProductRuntimeGenerationError("owner launch environment is invalid")


def _validate_owner_launch_inputs(
    request: LaunchRequest,
    lock: ProfileLock,
    pins: ProductOwnerOperationPins,
) -> None:
    if (
        type(lock) is not ProfileLock
        or not lock.held
        or lock.profile_id != pins.profile_id
        or lock.path
        != Path(
            next(
                profile
                for profile in pins.capsule.profiles
                if profile.profile_id == pins.profile_id
            ).lock.path
        )
    ):
        raise ProductRuntimeGenerationError("owner launch lacks its exact held profile lock")
    lock.validate_for_supervisor()
    info = os.fstat(lock.fd)
    profile = next(item for item in pins.capsule.profiles if item.profile_id == pins.profile_id)
    if (
        info.st_dev,
        info.st_ino,
        info.st_uid,
        stat.S_IFMT(info.st_mode),
        stat.S_IMODE(info.st_mode),
    ) != (
        profile.lock.device,
        profile.lock.inode,
        profile.lock.owner_uid,
        stat.S_IFREG,
        profile.lock.mode,
    ) or info.st_nlink != 1:
        raise ProductRuntimeGenerationError("owner launch lock identity differs from capsule")
    codex = next((entry for entry in pins.capsule.executables if entry.name == "codex"), None)
    if (
        codex is None
        or not request.argv
        or request.argv[0] != codex.identity.physical.path
        or request.runtime_id != pins.owner_identity.runtime_id
        or request.generation_id != str(pins.owner_identity.generation)
        or request.capsule_digest != pins.capsule_digest
        or request.provider_id != pins.provider_id
        or request.profile_id != pins.profile_id
        or request.settings_digest != pins.settings_digest
    ):
        raise ProductRuntimeGenerationError("owner launch request differs from retained pins")


@dataclass(frozen=True, slots=True)
class _ProductRuntimeTestComposition:
    """Private direct-construction seam for offline fake owner-composition tests."""

    pins: ProductOwnerOperationPinSet
    launch_handler: LaunchHandler
    resolution_handler: ResolutionHandler
    process_boundary_v2: ProcessBoundaryV2
    process_boundary_context: ProcessBoundaryContext
    expected_codex_settings: CodexRunnerSettings | None = None


@dataclass(frozen=True, slots=True)
class _ProductRuntimeOwnerComposition:
    """Code-owned process-bound composition derived from one verified owner."""

    pins: ProductOwnerOperationPinSet
    launch_handler: LaunchHandler
    resolution_handler: ResolutionHandler
    process_boundary_context: ProcessBoundaryContext
    runner_composition: CodexRunnerComposition
    supervisors: dict[tuple[str, str], ProcessScopeSupervisor]
    offline_composition: Any


@dataclass(slots=True)
class _ActiveBoundaryCandidate:
    request: ProcessBoundaryRequest
    proof: ProcessBoundaryProofV2
    binding: _OwnerOperationBinding
    session_context: Any
    session: ProcessUseRecoverySession
    consumed: bool = False


class _ActiveRecoveryNoStopGuard:
    """Exact active Task recovery cannot stop a unit after owner cleanup completed."""

    def hold_stop(self, **_identity: Any) -> Any:
        raise ProductRuntimeGenerationError("active Task recovery cannot stop a live unit")


class _ProductGenerationOperationSource:
    """Generation-owned verifier over the current control head and invocation journal."""

    def __init__(
        self,
        resources: ProductRuntimeResources,
        owner_lock: LocalOwnerLock,
        owner_identity: RuntimeOwnerIdentity,
        cancellation: asyncio.Event,
    ) -> None:
        self.resources = resources
        self.owner_lock = owner_lock
        self.owner_identity = owner_identity
        self.generation = str(owner_identity.generation)
        self.cancellation = cancellation
        self._stop_committed = False
        self._stop_command_id: str | None = None
        self._recovery_recorded = False

    def _mark_stop_verified(self, command_id: str) -> None:
        self.owner_lock.validate_for_root(
            self.resources.paths.state_root,
            (self.resources.root_device, self.resources.root_inode),
        )
        self.resources.validate_storage()
        head = self.resources.control.get_head()
        stop = getattr(head, "stop_command", None)
        if (
            getattr(head, "runtime_id", None) != self.owner_identity.runtime_id
            or getattr(head, "recovery_only", True)
            or getattr(getattr(head, "owner", None), "identity", None) != self.owner_identity
            or getattr(getattr(head, "owner", None), "state", None) != "STOPPING"
            or stop is None
            or stop.outcome != "PENDING"
            or stop.command.operation != "STOP"
            or stop.command.target_generation != self.owner_identity.generation
            or stop.command.command_id != command_id
            or self.resources.control.get_command(command_id) != stop
        ):
            raise ProductRuntimeGenerationError("STOPPING transition cannot be recorded")
        self._stop_committed = True
        self._stop_command_id = command_id

    def _mark_recovery_verified(self) -> None:
        self.owner_lock.validate_for_root(
            self.resources.paths.state_root,
            (self.resources.root_device, self.resources.root_inode),
        )
        self.resources.validate_storage()
        head = self.resources.control.get_head()
        owner = getattr(head, "owner", None)
        if (
            getattr(head, "runtime_id", None) != self.owner_identity.runtime_id
            or getattr(head, "recovery_only", True)
            or owner is None
            or owner.identity != self.owner_identity
            or owner.state != "RECOVERY_REQUIRED"
            or owner.process != read_current_process_identity()
        ):
            raise ProductRuntimeGenerationError("recovery transition cannot be recorded")
        self._recovery_recorded = True

    def validate(
        self,
        binding: object,
        *,
        for_launch: bool,
        active_task_recovery: bool = False,
    ) -> None:
        """Re-read generation authority and retained process-use evidence."""
        from agent_harness.providers.codex.recovery_capsule import (
            load_recovery_capsule,
            verify_capsule_physical_identities,
        )
        from agent_harness.runtime.product_owner_operation import _OwnerOperationBinding

        if type(binding) is not _OwnerOperationBinding:
            raise ProductRuntimeGenerationError("owner operation binding is invalid")
        if asyncio.current_task() is not binding.owner_task:
            raise ProductRuntimeGenerationError("owner operation is outside its owning task")
        if (
            binding.generation != self.generation
            or binding.pins.owner_identity != self.owner_identity
            or binding.lease._owner_task is not binding.owner_task
            or binding.lease.generation != self.generation
            or binding.lease._gate._active_lease is not binding.lease
        ):
            raise ProductRuntimeGenerationError("owner operation identity is no longer current")
        binding.task_lock.revalidate(binding.task_key)
        self.owner_lock.validate_for_root(
            self.resources.paths.state_root,
            (self.resources.root_device, self.resources.root_inode),
        )
        self.resources.validate_storage()
        self.resources.revalidate_manifest()
        self.resources.revalidate_provider_runtime_configuration()
        if read_current_process_identity() != binding.pins.owner_process:
            raise ProductRuntimeGenerationError("owner process identity changed")

        head = self.resources.control.get_head()
        owner = getattr(head, "owner", None)
        pins = binding.pins
        if (
            getattr(head, "runtime_id", None) != self.owner_identity.runtime_id
            or getattr(head, "recovery_only", True)
            or owner is None
            or owner.identity != self.owner_identity
            or owner.process != pins.owner_process
            or owner.execution_basis
            not in ("CODEX_PROCESS_BOUND_V1", "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1")
            or owner.resource_digest != pins.resource_digest
            or owner.provider_recovery_capsule_digest != pins.capsule_digest
            or pins.execution_basis != owner.execution_basis
            or self.resources.provider_runtime_observation.digest != pins.settings_digest
        ):
            raise ProductRuntimeGenerationError("durable owner or provider pins changed")
        capsule = load_recovery_capsule(
            self.resources.invocations,
            self.owner_identity.runtime_id,
            self.owner_identity.generation,
            expected_sha256=pins.capsule_digest,
        )
        if capsule != pins.capsule:
            raise ProductRuntimeGenerationError("retained recovery capsule changed")
        verify_capsule_physical_identities(capsule)

        phase = getattr(owner, "state", None)
        if active_task_recovery and (
            phase != "RUNNING"
            or self.cancellation.is_set()
            or self._stop_committed
            or self._recovery_recorded
            or binding.lease._gate.admission_closed
        ):
            raise ProductRuntimeGenerationError(
                "active Task recovery requires open RUNNING owner authority"
            )
        if for_launch:
            if (
                phase != "RUNNING"
                or self.cancellation.is_set()
                or self._stop_committed
                or self._recovery_recorded
                or binding.lease._gate.admission_closed
            ):
                raise ProductRuntimeGenerationError("new process-use admission is not RUNNING")
        elif phase == "RUNNING":
            if (
                self.cancellation.is_set()
                or self._stop_committed
                or self._recovery_recorded
                or binding.lease._gate.admission_closed
            ):
                raise ProductRuntimeGenerationError("RUNNING phase is inconsistent with its fence")
        elif phase == "STOPPING":
            stop = getattr(head, "stop_command", None)
            if (
                not self._stop_committed
                or not self._stop_command_id
                or not self.cancellation.is_set()
                or stop is None
                or stop.outcome != "PENDING"
                or stop.command.operation != "STOP"
                or stop.command.target_generation != self.owner_identity.generation
                or stop.command.command_id != self._stop_command_id
                or self.resources.control.get_command(self._stop_command_id) != stop
                or not binding.lease._gate.admission_closed
            ):
                raise ProductRuntimeGenerationError("STOPPING authority is not verified")
        elif phase == "RECOVERY_REQUIRED":
            if (
                not self._recovery_recorded
                or not self.cancellation.is_set()
                or not binding.lease._gate.admission_closed
            ):
                raise ProductRuntimeGenerationError("recovery transition is not verified")
        else:
            raise ProductRuntimeGenerationError("durable owner phase does not permit cleanup")

        evidence = binding.launch_evidence
        if evidence is not None:
            process_use_id = evidence.process_use_record.intent.process_use_id
            current = self.resources.invocations.get_process_use(process_use_id)
            original = evidence.process_use_record
            recovery_append = (
                active_task_recovery
                and current is not None
                and current.intent == original.intent
                and current.events[:-1] == original.events
                and len(current.events) == len(original.events) + 1
                and current.events[-1].event_kind == "PROVEN_EMPTY"
                and current.events[-1].sequence == original.events[-1].sequence + 1
                and current.events[-1].event_digest
                == hashlib.sha256(current.events[-1].event_payload).hexdigest()
            )
            if current != original and not recovery_append:
                raise ProductRuntimeGenerationError("process-use journal evidence changed")
            evidence.validate_for(pins, binding.operation)


class ProductRuntimeGeneration:
    """Bind one already-running owner generation to all Project runners and one fence."""

    def __init__(
        self,
        resources: ProductRuntimeResources,
        owner_lock: LocalOwnerLock,
        owner_identity: RuntimeOwnerIdentity,
        *,
        process_boundary: ProcessBoundary | None = None,
        cancellation: asyncio.Event | None = None,
        _test_composition: _ProductRuntimeTestComposition | None = None,
        _owner_composition: _ProductRuntimeOwnerComposition | None = None,
    ) -> None:
        if not isinstance(resources, ProductRuntimeResources):
            raise ProductRuntimeGenerationError("Product Runtime resources are required")
        if not isinstance(owner_lock, LocalOwnerLock):
            raise ProductRuntimeGenerationError("the held owner lock is required")
        if not isinstance(owner_identity, RuntimeOwnerIdentity):
            raise ProductRuntimeGenerationError("the claimed owner identity is required")
        if process_boundary is not None and not callable(process_boundary):
            raise ProductRuntimeGenerationError("process boundary must be callable")
        if (
            _test_composition is not None
            and type(_test_composition) is not _ProductRuntimeTestComposition
        ):
            raise ProductRuntimeGenerationError("private test composition is invalid")
        if _test_composition is not None and process_boundary is not None:
            raise ProductRuntimeGenerationError(
                "private test composition cannot install legacy process cleanup"
            )
        if _test_composition is not None and _owner_composition is not None:
            raise ProductRuntimeGenerationError("test and owner compositions cannot be combined")
        if owner_identity.runtime_id != resources.manifest_observation.manifest.runtime_id:
            raise ProductRuntimeGenerationError("owner Runtime identity does not match resources")
        if resources.control.mode != "PRODUCT_DISPATCH":
            raise ProductRuntimeGenerationError("Product dispatch control mode is required")

        self.resources = resources
        self._owner_lock = owner_lock
        self.owner_identity = owner_identity
        self.generation = str(owner_identity.generation)
        self.cancellation = cancellation if cancellation is not None else asyncio.Event()
        self.process_boundary = process_boundary
        self.process_use_gate = ProductProcessUseGate(self.generation)
        self._recovery_recorded = False
        self._failure: str | None = None
        self._stop_committed = False
        self._stop_command_id: str | None = None
        self._operation_source = _ProductGenerationOperationSource(
            resources, owner_lock, owner_identity, self.cancellation
        )
        self._test_composition = _test_composition
        self._owner_composition = _owner_composition
        codex_composition = (
            self._validate_test_composition(_test_composition)
            if _test_composition is not None
            else self._validate_owner_composition(_owner_composition)
            if _owner_composition is not None
            else None
        )
        self._owner_operation_coordinator = (
            ProductOwnerOperationCoordinator(
                self.generation,
                _test_composition.pins
                if _test_composition is not None
                else cast(_ProductRuntimeOwnerComposition, _owner_composition).pins,
                _test_composition.launch_handler
                if _test_composition is not None
                else cast(_ProductRuntimeOwnerComposition, _owner_composition).launch_handler,
                _test_composition.resolution_handler
                if _test_composition is not None
                else cast(_ProductRuntimeOwnerComposition, _owner_composition).resolution_handler,
                generation_source=self._operation_source,
                offline_composition=(
                    None if _owner_composition is None else _owner_composition.offline_composition
                ),
            )
            if _test_composition is not None or _owner_composition is not None
            else None
        )
        self._owner_loop_claim_lock = threading.Lock()
        self._owner_loop_claimed = False

        self._validate_initial_state()
        self.handoff = GenerationDispatchHandoff(
            self.generation,
            generation_is_active=self._generation_is_active,
        )
        self._active_boundary_candidates: dict[int, _ActiveBoundaryCandidate] = {}
        workspaces = resources.workspace_managers
        self.bindings = tuple(
            ProductProjectBinding(
                project_id=base.project_id,
                role_id=base.role_id,
                task_store=resources.tasks,
                runner=ProductRunner(
                    state_root=resources.paths.state_root,
                    project_id=base.project_id,
                    role_id=base.role_id,
                    configuration_store=resources.configuration,
                    execution_store=resources.execution,
                    invocation_store=resources.invocations,
                    content_store=resources.artifacts,
                    task_store=resources.tasks,
                    catalog=resources.catalog,
                    workspaces=workspaces[index],
                    adapter_factory=(
                        codex_composition.adapter_factory
                        if codex_composition is not None
                        else lambda _context: FakeProviderAdapter(fixture_test_only=True)
                    ),
                    quota_observer=(
                        codex_composition.observe_quota
                        if codex_composition is not None
                        else _fake_quota_observer
                    ),
                    candidate_admission=(
                        codex_composition.candidate_admission
                        if codex_composition is not None
                        else None
                    ),
                    settings=(
                        codex_composition.runner_settings if codex_composition is not None else None
                    ),
                    process_boundary=process_boundary,
                    process_boundary_v2=(
                        self._test_boundary_for_project(base.project_id, _test_composition)
                        if _test_composition is not None
                        else self._owner_boundary_for_project(base.project_id, _owner_composition)
                        if _owner_composition is not None
                        else None
                    ),
                    process_boundary_proof_consumer_v2=(
                        self._owner_boundary_consumer_for_project(
                            base.project_id, _owner_composition
                        )
                        if _owner_composition is not None
                        else None
                    ),
                    process_boundary_context=(
                        _test_composition.process_boundary_context
                        if _test_composition is not None
                        else _owner_composition.process_boundary_context
                        if _owner_composition is not None
                        else None
                    ),
                    dispatch_handoff=self.handoff,
                    dispatch_generation=self.generation,
                    process_use_gate=self.process_use_gate,
                    process_use_generation=self.generation,
                    owner_operation_coordinator=(
                        self._owner_operation_coordinator
                        if self._test_composition is not None or self._owner_composition is not None
                        else self._owner_operation_coordinator_for_runner()
                    ),
                ),
            )
            for index, base in enumerate(resources.bindings)
        )

    @classmethod
    async def _prepare_process_bound_owner(
        cls,
        resources: ProductRuntimeResources,
        owner_lock: LocalOwnerLock,
        owner_identity: RuntimeOwnerIdentity,
        *,
        cancellation: asyncio.Event | None = None,
        _manager_capture: Any = prelaunch_manager_root,
        _offline_composition: Any = None,
    ) -> ProductRuntimeGeneration:
        """Prepare code-owned process-bound runners for an already RUNNING owner."""
        from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition
        from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
        from agent_harness.runtime.product_systemd_fake_composition import (
            ProductSystemdFakeComposition,
        )

        if type(_offline_composition) not in (
            ProductOfflineComposition,
            ProductSystemdFakeComposition,
            ProductLiveCodexComposition,
        ):
            raise ProductRuntimeGenerationError(
                "process-bound owner requires the complete private offline composition"
            )
        if _manager_capture is not prelaunch_manager_root:
            raise ProductRuntimeGenerationError(
                "manager capture alone cannot select process-bound composition"
            )
        selected_basis = (
            "CODEX_PROCESS_BOUND_V1"
            if type(_offline_composition)
            in (ProductOfflineComposition, ProductLiveCodexComposition)
            else "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
        )
        retained_owner = resources.control.get_head().owner
        if (
            retained_owner is None
            or retained_owner.identity != owner_identity
            or retained_owner.execution_basis != selected_basis
        ):
            raise ProductRuntimeGenerationError(
                "process-bound composition differs from the retained owner basis"
            )
        try:
            _offline_composition.validate(resources)
        except Exception as error:
            raise ProductRuntimeGenerationError(
                "private offline process composition pins are invalid"
            ) from error
        pins, context, runner_composition = await cls._derive_owner_composition(
            resources, owner_lock, owner_identity, _offline_composition
        )
        supervisors: dict[tuple[str, str], ProcessScopeSupervisor] = {}
        placements: dict[tuple[str, str], ProcessUseLaunchPlacement] = {}
        provider = resources.provider_runtime_observation.settings
        assert provider is not None

        async def launch(request: LaunchRequest, lock: Any) -> OwnerOperationLaunchEvidence:
            # The coordinator admits one operation at a time and keeps unresolved evidence active.
            # A later launch therefore proves prior evidence was resolved before these maps reset.
            supervisors.clear()
            placements.clear()
            if type(request) not in (TaskProcessUseLaunchRequest, QuotaProcessUseLaunchRequest):
                raise ProductRuntimeGenerationError("owner launch request type is invalid")
            selected = _resolve_owner_profile_pin(pins, request.profile_id)
            if (
                isinstance(request, TaskProcessUseLaunchRequest)
                and (
                    request.invocation_key.scope.project_id,
                    request.profile_id,
                )
                not in selected.capsule.project_profiles
            ):
                raise ProductRuntimeGenerationError(
                    "Task Project/profile is absent from owner pins"
                )
            profile_root = provider.profiles_root / request.profile_id
            layout = CodexProfileLayout(
                profile_id=request.profile_id,
                profile_dir=profile_root,
                codex_home=profile_root / "codex",
                home=profile_root / "home",
                tmp=profile_root / "tmp",
                xdg_config_home=profile_root / "home" / ".config",
                xdg_data_home=profile_root / "home" / ".local" / "share",
                xdg_cache_home=profile_root / "home" / ".cache",
                xdg_state_home=profile_root / "home" / ".local" / "state",
            )
            expected_argv = build_app_server_argv(provider.codex_binary)
            expected_environment = build_child_environment(layout, path=provider.path)
            if (
                tuple(request.argv) != expected_argv
                or _environment_dict(request.environment) != dict(expected_environment)
                or request.cwd != str(layout.home)
            ):
                raise ProductRuntimeGenerationError(
                    "owner launch inputs differ from Codex settings"
                )
            verify_home_integrity(layout)
            _validate_owner_launch_inputs(request, lock, selected)
            if isinstance(request, TaskProcessUseLaunchRequest):
                launch_context = new_task_launch_context(
                    selected.capsule,
                    resources.invocations,
                    request.invocation_key,
                    request.profile_id,
                    expected_manager_anchor_identity=selected.manager_anchor_identity,
                    offline_composition=_offline_composition,
                )
            else:
                launch_context = new_quota_launch_context(
                    selected.capsule,
                    resources.invocations,
                    request.observation_id,
                    request.profile_id,
                    expected_manager_anchor_identity=selected.manager_anchor_identity,
                    offline_composition=_offline_composition,
                )
            duplicate = lock.duplicate_for_supervisor()
            scope = ScopeLaunch(
                provider.scope,
                duplicate,
                launch_context.identity.launch_token,
                launch_context,
            )
            launch_spec = LaunchSpec(
                argv=tuple(request.argv),
                env=_environment_dict(request.environment),
                cwd=request.cwd,
                scope=scope,
            )
            result_id = f"owner.result.{secrets.token_hex(16)}"
            supervisor = ProcessScopeSupervisor(
                launch_spec, request_id=request.request_id, result_id=result_id
            )
            supervisors[(request.request_id, result_id)] = supervisor
            try:
                streams = await supervisor.start()
                placement = ProcessUseLaunchPlacement(request.request_id, result_id, streams)
                placements[(request.request_id, result_id)] = placement
                record = resources.invocations.get_process_use(
                    launch_context.identity.process_use_id
                )
                if record is None or len(record.events) != 1:
                    raise ProductRuntimeGenerationError(
                        "journaled process-use launch lacks exact OBSERVED readback"
                    )
                parent = record.intent
                typed_intent = decode_process_use_intent_v2(
                    parent.intent_payload, parent, selected.capsule
                )
                observed_event = record.events[0]
                if observed_event.event_kind != "OBSERVED" or observed_event.sequence != 1:
                    raise ProductRuntimeGenerationError(
                        "journaled process-use launch history is not intent-to-OBSERVED"
                    )
                observed = decode_observed_process_use_v2(
                    observed_event.event_payload, parent, typed_intent, selected.capsule
                )
                evidence = OwnerOperationLaunchEvidence(
                    placement=placement,
                    supervisor=supervisor,
                    supervisor_request_id=request.request_id,
                    supervisor_result_id=result_id,
                    typed_intent=typed_intent,
                    process_use_record=record,
                    observed=observed,
                    observed_event=observed_event,
                    manager_anchor_identity=selected.manager_anchor_identity,
                )
                return evidence
            except BaseException:
                # Keep ambiguous launches and their lock descriptors reachable for diagnosis.
                raise

        async def resolve(
            request: ProcessUseResolutionRequest,
            receipt: ExternalAppServerJoinReceipt,
        ) -> ProcessUseTerminalReply | None:
            supervisor = supervisors.get((request.request_id, request.result_id))
            placement = placements.get((request.request_id, request.result_id))
            if supervisor is None or type(receipt) is not ExternalAppServerJoinReceipt:
                raise ProductRuntimeGenerationError("owner resolution has no retained supervisor")
            # ProductOwnerOperationCoordinator performs the accepted finish, exact stop and proof.
            # This handler only confirms that the joined session belongs to the placed streams.
            if placement is None or not external_session_join_receipt_matches(
                placement.streams, receipt
            ):
                raise ProductRuntimeGenerationError("owner resolution join is mismatched")
            return None

        composition = _ProductRuntimeOwnerComposition(
            pins=pins,
            launch_handler=launch,
            resolution_handler=resolve,
            process_boundary_context=context,
            runner_composition=runner_composition,
            supervisors=supervisors,
            offline_composition=_offline_composition,
        )
        return cls(
            resources,
            owner_lock,
            owner_identity,
            cancellation=cancellation,
            _owner_composition=composition,
        )

    @classmethod
    async def _derive_owner_composition(
        cls,
        resources: ProductRuntimeResources,
        owner_lock: LocalOwnerLock,
        owner_identity: RuntimeOwnerIdentity,
        offline_composition: Any,
    ) -> tuple[
        ProductOwnerOperationPinSet,
        ProcessBoundaryContext,
        CodexRunnerComposition,
    ]:
        from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition
        from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
        from agent_harness.runtime.product_systemd_fake_composition import (
            ProductSystemdFakeComposition,
        )

        if type(offline_composition) in (ProductOfflineComposition, ProductLiveCodexComposition):
            selected_basis = "CODEX_PROCESS_BOUND_V1"
        elif type(offline_composition) is ProductSystemdFakeComposition:
            selected_basis = "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
        else:
            raise ProductRuntimeGenerationError("owner composition type is invalid")

        try:
            owner_lock.validate_for_root(
                resources.paths.state_root, (resources.root_device, resources.root_inode)
            )
            resources.validate()
            head = resources.control.get_head()
            owner = head.owner
            if (
                owner is None
                or owner.identity != owner_identity
                or owner.state != "RUNNING"
                or owner.execution_basis != selected_basis
                or owner.process != read_current_process_identity()
            ):
                raise ProductRuntimeGenerationError("process-bound owner identity is not current")
            lock_stat = (resources.paths.state_root / "runtime-owner.lock").stat()
            resource_digest = resources.fixed_resource_digest(
                (
                    lock_stat.st_dev,
                    lock_stat.st_ino,
                    lock_stat.st_uid,
                    stat.S_IMODE(lock_stat.st_mode),
                )
            )
            if resource_digest != owner.resource_digest:
                raise ProductRuntimeGenerationError("process-bound owner resource digest changed")
            provider = resources.provider_runtime_observation
            if provider.settings is None or provider.digest is None:
                raise ProductRuntimeGenerationError("Codex provider settings are unavailable")
            capsule = load_recovery_capsule(
                resources.invocations,
                owner_identity.runtime_id,
                owner_identity.generation,
                expected_sha256=owner.provider_recovery_capsule_digest,
            )
            if (
                type(capsule) is not RecoveryCapsuleV2
                or capsule.provider_runtime_digest != provider.digest
                or capsule.provider_runtime_digest != provider.digest
                or capsule.project_profiles is None
                or set(project for project, _profile in capsule.project_profiles)
                != {binding.project_id for binding in resources.bindings}
                or {profile for _project, profile in capsule.project_profiles}
                != {profile.profile_id for profile in capsule.profiles}
            ):
                raise ProductRuntimeGenerationError("retained capsule membership is incomplete")
            verify_capsule_physical_identities(capsule)
            if type(offline_composition) is ProductOfflineComposition:
                manager_context = offline_composition.capture_manager(capsule)
            else:
                manager_context = prelaunch_manager_root(capsule)
            async with manager_context as manager_root:
                if (
                    type(manager_root) is not PrelaunchManagerRoot
                    or manager_root.anchor.capsule_digest != capsule_sha256(capsule)
                    or manager_root.control_group
                    != manager_root.anchor.before.manager_control_group
                    or manager_root.physical_identity
                    != manager_root.anchor.before.manager_control_group_root_identity
                ):
                    raise ProductRuntimeGenerationError("prelaunch manager anchor is mismatched")
                snapshot = manager_root.anchor.before
                if type(snapshot) is not ManagerAnchorSnapshot:
                    raise ProductRuntimeGenerationError("prelaunch manager snapshot is invalid")
                final_snapshot = await manager_root.anchor.revalidate()
                if not same_retained_manager_identity(final_snapshot, snapshot):
                    raise ProductRuntimeGenerationError("prelaunch manager identity changed")
            settings = CodexRunnerSettings(
                codex_binary=provider.settings.codex_binary,
                profiles_root=provider.settings.profiles_root,
                path=provider.settings.path,
                cli_version=provider.settings.cli_version,
                scope=provider.settings.scope,
                client_limits=provider.settings.client_limits,
                developer_control=_owner_developer_control_settings(offline_composition, resources),
                process_use_capsule=capsule,
                process_use_journal=resources.invocations,
            )
            pins = ProductOwnerOperationPinSet(
                tuple(
                    (
                        project_id,
                        profile_id,
                        ProductOwnerOperationPins(
                            owner_identity=owner_identity,
                            owner_process=owner.process,
                            execution_basis=cast(
                                Literal[
                                    "CODEX_PROCESS_BOUND_V1",
                                    "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
                                ],
                                owner.execution_basis,
                            ),
                            resource_digest=resource_digest,
                            provider_id="provider.codex",
                            profile_id=profile_id,
                            settings_digest=provider.digest,
                            capsule=capsule,
                            capsule_digest=capsule_sha256(capsule),
                            manager_anchor_identity=snapshot,
                        ),
                    )
                    for project_id, profile_id in capsule.project_profiles
                )
            )
            context = ProcessBoundaryContext(
                runtime_id=owner_identity.runtime_id,
                owner_generation=owner_identity.generation,
                capsule_digest=capsule_sha256(capsule),
            )
            return (
                pins,
                context,
                compose_codex_runner(
                    settings,
                    profile_lookup=lambda profile_id: _current_account_profile(
                        resources, profile_id
                    ),
                    account_hash_lookup=lambda profile_id: _current_account_hash(
                        resources, profile_id
                    ),
                ),
            )
        except ProductRuntimeGenerationError:
            raise
        except Exception as error:
            raise ProductRuntimeGenerationError(
                "process-bound owner composition could not be verified"
            ) from error

    def _validate_owner_composition(
        self, composition: _ProductRuntimeOwnerComposition
    ) -> CodexRunnerComposition:
        """Revalidate code-owned immutable pins immediately before binding runners."""
        if type(composition.pins) is not ProductOwnerOperationPinSet:
            raise ProductRuntimeGenerationError("owner composition pins are invalid")
        self._validate_owner_lock()
        self.resources.validate()
        self.resources.revalidate_manifest()
        self.resources.revalidate_provider_runtime_configuration()
        head = self.resources.control.get_head()
        owner = head.owner
        first = composition.pins.entries[0][2]
        if (
            owner is None
            or owner.identity != self.owner_identity
            or owner.state != "RUNNING"
            or owner.execution_basis
            not in ("CODEX_PROCESS_BOUND_V1", "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1")
            or owner.process != read_current_process_identity()
            or owner.provider_recovery_capsule_digest != first.capsule_digest
            or owner.resource_digest != first.resource_digest
            or self.resources.provider_runtime_observation.digest != first.settings_digest
            or composition.process_boundary_context.runtime_id != self.owner_identity.runtime_id
            or composition.process_boundary_context.owner_generation
            != self.owner_identity.generation
            or composition.process_boundary_context.capsule_digest != first.capsule_digest
            or not callable(composition.runner_composition.adapter_factory)
            or not callable(composition.runner_composition.observe_quota)
        ):
            raise ProductRuntimeGenerationError("code-owned process-bound pins changed")
        capsule = load_recovery_capsule(
            self.resources.invocations,
            self.owner_identity.runtime_id,
            self.owner_identity.generation,
            expected_sha256=owner.provider_recovery_capsule_digest,
        )
        if type(capsule) is not RecoveryCapsuleV2 or capsule != first.capsule:
            raise ProductRuntimeGenerationError("retained owner capsule changed")
        verify_capsule_physical_identities(capsule)
        if any(
            pin.owner_identity != self.owner_identity
            or pin.owner_process != owner.process
            or pin.execution_basis != owner.execution_basis
            or pin.resource_digest != owner.resource_digest
            or pin.settings_digest != self.resources.provider_runtime_observation.digest
            or pin.capsule is not capsule
            and pin.capsule != capsule
            or pin.capsule_digest != owner.provider_recovery_capsule_digest
            for _project, _profile, pin in composition.pins.entries
        ):
            raise ProductRuntimeGenerationError("owner pin set contains changed evidence")
        if set((project, profile) for project, profile, _pin in composition.pins.entries) != set(
            capsule.project_profiles
        ):
            raise ProductRuntimeGenerationError("owner pin set membership differs from capsule")
        if {base.project_id for base in self.resources.bindings} != {
            project for project, _profile, _pins in composition.pins.entries
        }:
            raise ProductRuntimeGenerationError("owner Project/profile membership changed")
        return composition.runner_composition

    def _owner_boundary_for_project(
        self,
        project_id: str,
        composition: _ProductRuntimeOwnerComposition,
    ) -> ProcessBoundaryV2:
        """Prepare exact active Task recovery evidence and retain its lock for admission."""

        async def resolve(request: ProcessBoundaryRequest) -> ProcessBoundaryProofV2:
            if (
                type(request) is not ProcessBoundaryRequest
                or request.context != composition.process_boundary_context
                or request.provider_id != "provider.codex"
                or request.invocation_key.scope.project_id != project_id
                or (project_id, request.profile_id)
                not in {(project, profile) for project, profile, _pins in composition.pins.entries}
            ):
                raise ProductRuntimeGenerationError("typed Task boundary request is mismatched")
            coordinator = self._owner_operation_coordinator
            if coordinator is None:
                raise ProductRuntimeGenerationError("active Task recovery has no owner coordinator")
            try:
                binding = coordinator._claim_completed_task_cleanup(request.invocation_key)
            except ProductOwnerOperationError as error:
                raise ProductRuntimeGenerationError(
                    "current-generation Task boundary requires accepted recovery evidence"
                ) from error
            coordinator._validate_claimed_task_cleanup(
                binding, request.invocation_key, active_task_recovery=True
            )
            pins = _resolve_owner_profile_pin(composition.pins, request.profile_id)
            if (
                request.invocation_key.scope.project_id != binding.task_key.project_id
                or request.invocation_key.scope.task_id != binding.task_key.task_id
                or request.profile_id != pins.profile_id
            ):
                raise ProductRuntimeGenerationError("active Task recovery binding differs")

            @asynccontextmanager
            async def recovery_fence() -> Any:
                coordinator._validate_claimed_task_cleanup(
                    binding, request.invocation_key, active_task_recovery=True
                )
                try:
                    yield None
                finally:
                    coordinator._validate_claimed_task_cleanup(
                        binding, request.invocation_key, active_task_recovery=True
                    )

            async def retain_exact_proof(
                _result: Any,
                profile_lock: Any,
            ) -> bool:
                coordinator._validate_claimed_task_cleanup(
                    binding, request.invocation_key, active_task_recovery=True
                )
                profile_lock.revalidate()
                return True

            from agent_harness.runtime.product_offline_composition import (
                ProductOfflineComposition,
            )

            session_context = recover_profile_process_use_session(
                self.owner_identity.runtime_id,
                self.owner_identity.generation,
                request.profile_id,
                pins.capsule,
                self.resources.invocations,
                recovery_fence=recovery_fence(),
                stop_guard=_ActiveRecoveryNoStopGuard(),
                target_invocation_key=request.invocation_key,
                _locked_result_consumer=retain_exact_proof,
                _authority_check=lambda: coordinator._validate_claimed_task_cleanup(
                    binding, request.invocation_key, active_task_recovery=True
                ),
                _offline_composition=(
                    composition.offline_composition
                    if type(composition.offline_composition) is ProductOfflineComposition
                    else None
                ),
            )
            candidate_id: int | None = None
            try:
                session = await session_context.__aenter__()
                coordinator._validate_claimed_task_cleanup(
                    binding, request.invocation_key, active_task_recovery=True
                )
                candidates = []
                for record in session.journal_records:
                    intent = decode_process_use_intent_v2(
                        record.intent.intent_payload, record.intent, pins.capsule
                    )
                    if (
                        type(intent) is TaskAttemptProcessUseIntentV2
                        and intent.invocation_key == request.invocation_key
                    ):
                        candidates.append((record, intent))
                if len(candidates) != 1:
                    raise ProductRuntimeGenerationError(
                        "active recovery did not retain one exact Task process use"
                    )
                record, intent = candidates[0]
                if not record.events or record.events[-1].event_kind != "PROVEN_EMPTY":
                    raise ProductRuntimeGenerationError(
                        "active recovery did not retain terminal PROVEN_EMPTY evidence"
                    )
                event = record.events[-1]
                proof = ProcessBoundaryProofV2(
                    request=request,
                    process_use_id=intent.process_use_id,
                    unit_name=intent.unit_name,
                    empty=True,
                    detail=f"PROVEN_EMPTY:{event.sequence}:{event.event_digest}",
                )
                candidate = _ActiveBoundaryCandidate(
                    request=request,
                    proof=proof,
                    binding=binding,
                    session_context=session_context,
                    session=session,
                )
                candidate_id = id(proof)
                self._active_boundary_candidates[candidate_id] = candidate

                async def release_candidate() -> None:
                    await self._release_active_boundary_candidate(candidate_id)

                coordinator._register_owner_visit_finalizer(
                    binding,
                    binding.task_key,
                    binding.task_lock,
                    binding.lease,
                    release_candidate,
                )
                return proof
            except BaseException:
                try:
                    await session_context.__aexit__(None, None, None)
                except BaseException:
                    pass
                if candidate_id is not None:
                    self._active_boundary_candidates.pop(candidate_id, None)
                raise

        return resolve

    def _owner_boundary_consumer_for_project(
        self,
        project_id: str,
        composition: _ProductRuntimeOwnerComposition,
    ) -> ProcessBoundaryProofConsumerV2:
        """Consume one exact recovery candidate under ProductRunner generation admission."""

        async def consume(
            request: ProcessBoundaryRequest,
            proof: ProcessBoundaryProofV2,
        ) -> bool:
            candidate_id = id(proof)
            candidate = self._active_boundary_candidates.get(candidate_id)
            if (
                candidate is None
                or candidate.proof is not proof
                or candidate.request != request
                or request.context != composition.process_boundary_context
                or request.provider_id != "provider.codex"
                or request.invocation_key.scope.project_id != project_id
                or candidate.consumed
            ):
                return False
            coordinator = self._owner_operation_coordinator
            if coordinator is None:
                return False
            binding = candidate.binding
            try:
                gate = binding.lease._gate
                if (
                    gate._active_lease is not binding.lease
                    or gate._admission_lease is not binding.lease
                    or gate._admission_task is not asyncio.current_task()
                    or gate.admission_closed
                ):
                    return False
                coordinator._validate_claimed_task_cleanup(
                    binding, request.invocation_key, active_task_recovery=True
                )
                candidate.session.profile_lock.revalidate()
                current = _read_generation_records(
                    self.resources.invocations,
                    binding.pins.capsule,
                    self.owner_identity.runtime_id,
                    self.owner_identity.generation,
                )
                if tuple(item.record for item in current) != candidate.session.journal_records:
                    return False
                matches = []
                for item in current:
                    intent = item.intent
                    if (
                        type(intent) is TaskAttemptProcessUseIntentV2
                        and intent.invocation_key == request.invocation_key
                    ):
                        matches.append(item)
                if (
                    len(matches) != 1
                    or matches[0].intent.profile_id != request.profile_id
                    or not matches[0].record.events
                    or matches[0].record.events[-1].event_kind != "PROVEN_EMPTY"
                    or matches[0].intent.process_use_id != proof.process_use_id
                    or matches[0].intent.unit_name != proof.unit_name
                    or proof.empty is not True
                ):
                    return False
                coordinator._validate_claimed_task_cleanup(
                    binding, request.invocation_key, active_task_recovery=True
                )
                candidate.session.profile_lock.revalidate()
                candidate.consumed = True
                return True
            except Exception:
                return False
            finally:
                await self._release_active_boundary_candidate(candidate_id)

        return consume

    async def _release_active_boundary_candidate(self, candidate_id: int) -> None:
        candidate = self._active_boundary_candidates.get(candidate_id)
        if candidate is None:
            return
        try:
            await candidate.session_context.__aexit__(None, None, None)
        except Exception:
            # STOP or cancellation invalidates the candidate. Context unwind releases its locks.
            pass
        finally:
            self._active_boundary_candidates.pop(candidate_id, None)

    def _validate_test_composition(
        self, composition: _ProductRuntimeTestComposition
    ) -> CodexRunnerComposition:
        """Validate private test pins and derive Codex ports from current resources."""
        try:
            self._validate_owner_lock()
            self.resources.validate()
            head = self.resources.control.get_head()
            owner = getattr(head, "owner", None)
            pins = composition.pins
            if (
                type(pins) is not ProductOwnerOperationPinSet
                or owner is None
                or owner.identity != self.owner_identity
                or owner.state != "RUNNING"
                or owner.execution_basis
                not in ("CODEX_PROCESS_BOUND_V1", "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1")
                or owner.process != read_current_process_identity()
                or owner.process != pins.entries[0][2].owner_process
                or pins.entries[0][2].owner_identity != self.owner_identity
                or pins.entries[0][2].resource_digest != owner.resource_digest
                or pins.entries[0][2].settings_digest
                != self.resources.provider_runtime_observation.digest
                or owner.provider_recovery_capsule_digest != pins.entries[0][2].capsule_digest
            ):
                raise ProductRuntimeGenerationError("test composition owner pins do not match")
            capsule = load_recovery_capsule(
                self.resources.invocations,
                self.owner_identity.runtime_id,
                self.owner_identity.generation,
                expected_sha256=owner.provider_recovery_capsule_digest,
            )
            if (
                type(capsule) is not RecoveryCapsuleV2
                or capsule != pins.entries[0][2].capsule
                or capsule.provider_runtime_digest
                != self.resources.provider_runtime_observation.digest
            ):
                raise ProductRuntimeGenerationError("test composition capsule does not match")
            verify_capsule_physical_identities(capsule)
            if set((project_id, profile_id) for project_id, profile_id, _ in pins.entries) != set(
                capsule.project_profiles
            ):
                raise ProductRuntimeGenerationError("test composition membership is incomplete")
            if {project_id for project_id, _ in capsule.project_profiles} - {
                binding.project_id for binding in self.resources.bindings
            }:
                raise ProductRuntimeGenerationError("test composition Project membership changed")
            owner_lock_stat = (self.resources.paths.state_root / "runtime-owner.lock").stat()
            resource_digest = self.resources.fixed_resource_digest(
                (
                    owner_lock_stat.st_dev,
                    owner_lock_stat.st_ino,
                    owner_lock_stat.st_uid,
                    stat.S_IMODE(owner_lock_stat.st_mode),
                )
            )
            if any(
                entry[2].owner_identity != self.owner_identity
                or entry[2].owner_process != owner.process
                or entry[2].execution_basis != owner.execution_basis
                or entry[2].resource_digest != resource_digest
                or entry[2].settings_digest != self.resources.provider_runtime_observation.digest
                or entry[2].capsule != capsule
                or entry[2].capsule_digest != owner.provider_recovery_capsule_digest
                for entry in pins.entries
            ):
                raise ProductRuntimeGenerationError("test composition pins changed")
            context = composition.process_boundary_context
            if (
                type(context) is not ProcessBoundaryContext
                or context.runtime_id != self.owner_identity.runtime_id
                or context.owner_generation != self.owner_identity.generation
                or context.capsule_digest != owner.provider_recovery_capsule_digest
                or not callable(composition.process_boundary_v2)
                or not callable(composition.launch_handler)
                or not callable(composition.resolution_handler)
            ):
                raise ProductRuntimeGenerationError("test composition boundary is invalid")
            provider = self.resources.provider_runtime_observation.settings
            if provider is None or self.resources.provider_runtime_observation.digest is None:
                raise ProductRuntimeGenerationError("test Codex settings are unavailable")
            codex_settings = CodexRunnerSettings(
                codex_binary=provider.codex_binary,
                profiles_root=provider.profiles_root,
                path=provider.path,
                cli_version=provider.cli_version,
                scope=provider.scope,
                client_limits=provider.client_limits,
                process_use_capsule=capsule,
                process_use_journal=self.resources.invocations,
            )
            if (
                composition.expected_codex_settings is not None
                and composition.expected_codex_settings != codex_settings
            ):
                raise ProductRuntimeGenerationError("injected Codex settings differ from resources")
            return compose_codex_runner(
                codex_settings,
                profile_lookup=lambda profile_id: _current_account_profile(
                    self.resources, profile_id
                ),
                account_hash_lookup=lambda profile_id: _current_account_hash(
                    self.resources, profile_id
                ),
            )
        except ProductRuntimeGenerationError:
            raise
        except Exception as error:
            raise ProductRuntimeGenerationError("test composition validation failed") from error

    @staticmethod
    def _test_boundary_for_project(
        project_id: str,
        composition: _ProductRuntimeTestComposition,
    ) -> ProcessBoundaryV2:
        """Keep the injected resolver typed while making positive proof impossible."""

        async def resolve(request: ProcessBoundaryRequest) -> ProcessBoundaryProofV2:
            if (
                type(request) is not ProcessBoundaryRequest
                or request.context != composition.process_boundary_context
                or request.provider_id != "provider.codex"
                or (request.invocation_key.scope.project_id, request.profile_id)
                not in set((project, profile) for project, profile, _ in composition.pins.entries)
                or request.invocation_key.scope.project_id != project_id
            ):
                raise ProductRuntimeGenerationError("typed test boundary request is mismatched")
            proof = await composition.process_boundary_v2(request)
            if type(proof) is not ProcessBoundaryProofV2 or proof.request != request:
                raise ProductRuntimeGenerationError("typed test boundary response is mismatched")
            return ProcessBoundaryProofV2(
                request=request,
                process_use_id=proof.process_use_id,
                unit_name=proof.unit_name,
                empty=False,
                detail="private test composition cannot establish process-bound emptiness",
            )

        return resolve

    @property
    def recovery_failure(self) -> str | None:
        return self._failure

    @property
    def stop_committed(self) -> bool:
        """Whether BEGIN_STOP committed; this class never confirms STOPPED."""
        return self._stop_committed

    def _claim_owner_loop(self) -> bool:
        """Atomically permit exactly one in-process coordinator for this generation."""
        with self._owner_loop_claim_lock:
            if self._owner_loop_claimed:
                return False
            self._owner_loop_claimed = True
            return True

    async def stop(self, command_id: str) -> None:
        """Durably apply BEGIN_STOP under the dispatch fence, then signal cancellation."""
        if self._failure is not None or self._recovery_recorded:
            raise ProductRuntimeGenerationError("generation recovery evidence is unresolved")

        async def commit() -> None:
            for _attempt in range(3):
                self._validate_owner_lock()
                self.resources.validate_storage()
                try:
                    self.resources.revalidate_manifest()
                except ProductManifestError:
                    await self._require_recovery()
                    raise ProductRuntimeGenerationError("manifest changed before STOP")
                head = self.resources.control.get_head()
                self._require_running_head(head)
                record = self.resources.control.get_command(command_id)
                if (
                    record is None
                    or record.outcome != "PENDING"
                    or record.command.operation != "STOP"
                    or record.command.target_generation != self.owner_identity.generation
                ):
                    raise ProductRuntimeGenerationError(
                        "STOP command is not pending for this generation"
                    )
                await self.process_use_gate.close_admission(self.generation)
                self._validate_owner_lock()
                self.resources.validate_storage()
                try:
                    self.resources.revalidate_manifest()
                except ProductManifestError:
                    await self._require_recovery()
                    raise ProductRuntimeGenerationError("manifest changed before STOP")
                head = self.resources.control.get_head()
                self._require_running_head(head)
                record = self.resources.control.get_command(command_id)
                if (
                    record is None
                    or record.outcome != "PENDING"
                    or record.command.operation != "STOP"
                    or record.command.target_generation != self.owner_identity.generation
                ):
                    raise ProductRuntimeGenerationError(
                        "STOP command changed before durable transition"
                    )
                self._validate_owner_lock()
                self.resources.validate_storage()
                request = RuntimeControlWriteRequest(
                    write_id=_write_id("stop"),
                    runtime_id=self.owner_identity.runtime_id,
                    expected_revision=head.revision,
                    operation=BeginStop(
                        command_id=command_id,
                        owner_identity=self.owner_identity,
                    ),
                )
                try:
                    self.resources.control.apply(request)
                except RuntimeControlStoreConflict:
                    continue
                self._validate_owner_lock()
                self.resources.validate_storage()
                stopped = self.resources.control.get_head()
                if (
                    stopped.owner is None
                    or stopped.owner.identity != self.owner_identity
                    or stopped.owner.state != "STOPPING"
                    or stopped.stop_command is None
                    or stopped.stop_command.command.command_id != command_id
                ):
                    raise ProductRuntimeGenerationError("durable STOP state could not be verified")
                self._operation_source._mark_stop_verified(command_id)
                self._stop_committed = True
                self._stop_command_id = command_id
                return
            raise ProductRuntimeGenerationError("STOP control head kept changing")

        try:
            await self.handoff.stop(self.generation, commit)
        except BaseException:
            self._record_failure("durable STOP transition failed", signal_cancellation=False)
            raise
        finally:
            if self._stop_committed:
                self.cancellation.set()

    def _validate_initial_state(self) -> None:
        try:
            self._validate_owner_lock()
            self.resources.validate()
            head = self.resources.control.get_head()
            self._require_running_head(head)
        except ProductRuntimeGenerationError:
            raise
        except Exception as error:
            raise ProductRuntimeGenerationError("generation startup validation failed") from error

    async def _generation_is_active(self, generation: str) -> bool:
        if generation != self.generation:
            self.process_use_gate.fence_admission(self.generation)
            self.cancellation.set()
            return False
        if self._failure is not None or self._recovery_recorded:
            return False
        try:
            self._validate_owner_lock()
            self.resources.validate_storage()
        except Exception:
            self.process_use_gate.fence_admission(self.generation)
            self._record_failure("owner lock or Product storage identity is uncertain")
            return False

        try:
            self.resources.revalidate_manifest()
        except ProductManifestError:
            await self._require_recovery()
            return False
        except Exception:
            self.process_use_gate.fence_admission(self.generation)
            self._record_failure("manifest observation is uncertain")
            return False

        try:
            self.resources.revalidate_provider_runtime_configuration()
        except ProductProviderRuntimeConfigurationError:
            await self._require_recovery(
                "Product Runtime provider configuration changed or became invalid"
            )
            return False
        except Exception:
            self.process_use_gate.fence_admission(self.generation)
            self._record_failure("provider-runtime configuration observation is uncertain")
            return False

        try:
            self._validate_owner_lock()
            self.resources.validate_storage()
            head = self.resources.control.get_head()
            if not self._is_running_head(head):
                self.process_use_gate.fence_admission(self.generation)
                self._record_failure("durable owner state is not RUNNING")
                return False
        except Exception:
            self.process_use_gate.fence_admission(self.generation)
            self._record_failure("durable owner state is uncertain")
            return False
        return True

    async def fail_closed(
        self, reason: Literal["owner loop control or scheduler state is uncertain"]
    ) -> None:
        """Close future dispatches and persist a fixed recovery reason when possible."""
        self._record_failure(reason)
        await self._require_recovery(reason)

    async def _require_recovery(
        self,
        reason: str = "Product Runtime manifest changed or became invalid",
    ) -> None:
        try:
            await self.process_use_gate.close_admission(self.generation)
            for _attempt in range(3):
                self._validate_owner_lock()
                self.resources.validate_storage()
                head = self.resources.control.get_head()
                if head.owner is None or head.owner.identity != self.owner_identity:
                    raise ProductRuntimeGenerationError("owner identity changed before recovery")
                request = RuntimeControlWriteRequest(
                    write_id=_write_id("recovery"),
                    runtime_id=self.owner_identity.runtime_id,
                    expected_revision=head.revision,
                    operation=RequireRecovery(
                        owner_identity=self.owner_identity,
                        reason=reason,
                    ),
                )
                try:
                    self.resources.control.apply(request)
                except RuntimeControlStoreConflict:
                    continue
                self._validate_owner_lock()
                self.resources.validate_storage()
                recovered = self.resources.control.get_head()
                if (
                    recovered.owner is None
                    or recovered.owner.identity != self.owner_identity
                    or recovered.owner.state != "RECOVERY_REQUIRED"
                ):
                    raise ProductRuntimeGenerationError(
                        "durable recovery state could not be verified"
                    )
                self._operation_source._mark_recovery_verified()
                self._recovery_recorded = True
                return
            raise ProductRuntimeGenerationError("recovery control head kept changing")
        except Exception:
            self._record_failure("manifest recovery transition could not be verified")
        finally:
            self.cancellation.set()

    def _is_running_head(self, head: object) -> bool:
        return bool(
            getattr(head, "runtime_id", None) == self.owner_identity.runtime_id
            and getattr(head, "recovery_only", True) is False
            and getattr(getattr(head, "owner", None), "identity", None) == self.owner_identity
            and getattr(getattr(head, "owner", None), "state", None) == "RUNNING"
            and getattr(getattr(head, "owner", None), "process", None)
            == read_current_process_identity()
        )

    def _validate_owner_lock(self) -> None:
        self._owner_lock.validate_for_root(
            self.resources.paths.state_root,
            (self.resources.root_device, self.resources.root_inode),
        )

    def _validate_owner_operation(self, binding: object, *, for_launch: bool) -> None:
        """Delegate operation validation to this generation's retained concrete source."""
        self._operation_source.validate(binding, for_launch=for_launch)

    def _owner_operation_coordinator_for_runner(
        self,
    ) -> ProductOwnerOperationCoordinator | None:
        """Refuse to expose process-use requests from the fixed fake generation."""
        self._validate_owner_lock()
        self.resources.validate_storage()
        head = self.resources.control.get_head()
        self._require_running_head(head)
        owner = getattr(head, "owner", None)
        if getattr(owner, "execution_basis", None) != "FIXED_FAKE_V1":
            raise ProductRuntimeGenerationError(
                "Product owner process-use coordination is unavailable for this basis"
            )
        return None

    def _require_running_head(self, head: object) -> None:
        if not self._is_running_head(head):
            raise ProductRuntimeGenerationError("durable owner is not RUNNING for this generation")

    def _record_failure(self, reason: str, *, signal_cancellation: bool = True) -> None:
        self._failure = self._failure or reason
        if signal_cancellation:
            self.cancellation.set()


def _write_id(prefix: str) -> str:
    return f"{prefix}.{uuid.uuid4().hex}"


__all__ = ["ProductRuntimeGeneration", "ProductRuntimeGenerationError"]
