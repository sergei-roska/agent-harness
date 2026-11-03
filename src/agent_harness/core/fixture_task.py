"""Fixture-gated, re-entrant LangGraph task graph over the accepted offline Task steps."""

from __future__ import annotations

import asyncio
import base64
import contextvars
import hashlib
import sqlite3
import stat
from collections.abc import AsyncIterator, Awaitable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TypedDict, TypeVar

import aiosqlite
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langsmith.run_helpers import tracing_context
from pydantic import ConfigDict, Field, ValidationError, field_validator, model_validator

from agent_harness.contracts import (
    ArtifactRecord,
    ArtifactReference,
    ConfigurationSnapshot,
    ExecutionBundle,
    ProjectDefinition,
    RunScope,
    TaskRecord,
    validate_request_lineage,
)
from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.contracts.evaluation import EvaluationValidationError
from agent_harness.core.evaluation import (
    FixtureEvaluationPlan,
    evaluate_fixture_task,
    task_evaluation_input_sha256,
)
from agent_harness.core.fixture_scenario import (
    DEFAULT_FIXTURE_SCENARIO,
    FixtureScenario,
)
from agent_harness.core.offline_run import (
    DriverBusyError,
    OfflineRunDriver,
    OfflineRunObservation,
    _digest_json,
    _drain_owned_task,
    _GraphFormat,
    _initialize_graph_format,
    _preflight_graph_database,
    _relay_cancellation,
    _root_lock,
    _validate_graph_file,
)
from agent_harness.core.publication import publish_evaluation_report, publish_result_artifact
from agent_harness.core.run_projection import is_settled_known_outcome, project_terminal_run
from agent_harness.core.task_closure import close_task
from agent_harness.providers import ActionAuthorizer, ProviderAdapter
from agent_harness.state import (
    ExecutionWriteRequest,
    ProviderInvocationPlan,
    SQLiteArtifactContentStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
    SQLiteTaskStore,
    StorageCorruptionError,
    StorageUnavailable,
    TaskKey,
    TaskWriteRequest,
    UnsupportedStorageFormat,
    artifact_locator,
    validate_execution_write_receipt,
    validate_task_write_receipt,
)
from agent_harness.state.tasks import immutable_task_inputs

FixtureTaskStatus = Literal["CLOSED", "WAITING_RECONCILIATION", "CANCELLED_BEFORE_DISPATCH", "BUSY"]
ClosedTaskState = Literal["COMPLETED", "FAILED", "CANCELLED"]

_TASKS_NAME = "tasks.sqlite"
_ARTIFACTS_NAME = "artifacts.sqlite"
_TASK_GRAPH_NAME = "task_graph.sqlite"
_RUNNER_LOCK_NAME = ".agent-harness-fixture-task.lock"

_TASK_GRAPH_FORMAT = _GraphFormat(
    format_id="agent-harness-fixture-task-graph",
    version=1,
    application_id=1096111178,
)
_THREAD_PREFIX = "fixture-task-v1-"
_ENCODING = "agent-harness-fixture-task-v1"
_MAX_OUTPUTS = 64
_NODE_NAMES = (
    "configure",
    "create_task",
    "prepare_run",
    "attach",
    "execute",
    "publish_results",
    "evaluate_and_report",
    "project",
    "close",
)
_STOP_STATUSES = frozenset(
    {"CLOSED", "WAITING_RECONCILIATION", "CANCELLED_BEFORE_DISPATCH", "BUSY"}
)
_ROUTES = frozenset({"publish_results", "project"})
_TERMINAL_TASK_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
_CREATE_REASON = "Create fixture Task."
_ATTACH_REASON = "Attach fixture Run."
_T = TypeVar("_T")


class FixtureTaskError(Exception):
    """Base exception for the fixture Task graph runner."""


class FixtureTaskConflict(FixtureTaskError):
    """Stored facts differ from the spec; the preflight stopped before any write."""


class FixtureTaskInconsistent(FixtureTaskError):
    """Graph state or retained facts contradict the pinned spec or each other."""


class _TaskGraphSQLiteError(Exception):
    """A SQLite error raised by the task-graph saver or its connection lifecycle."""


class _TaskGraphSaver(AsyncSqliteSaver):
    @classmethod
    @asynccontextmanager
    async def from_conn_string(cls, conn_string: str) -> AsyncIterator[_TaskGraphSaver]:
        async with aiosqlite.connect(conn_string) as connection:
            yield cls(connection)

    async def setup(self) -> None:
        await self._wrap_sqlite_errors(super().setup())

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return await self._wrap_sqlite_errors(super().aget_tuple(config))

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return await self._wrap_sqlite_errors(
            super().aput(config, checkpoint, metadata, new_versions)
        )

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        await self._wrap_sqlite_errors(super().aput_writes(config, writes, task_id, task_path))

    @staticmethod
    async def _wrap_sqlite_errors(operation: Awaitable[_T]) -> _T:
        try:
            return await operation
        except sqlite3.Error as error:
            raise _TaskGraphSQLiteError from error


@asynccontextmanager
async def _open_task_graph_saver(path: Path) -> AsyncIterator[_TaskGraphSaver]:
    saver_context = _TaskGraphSaver.from_conn_string(str(path))
    try:
        saver = await saver_context.__aenter__()
    except sqlite3.Error as error:
        raise _TaskGraphSQLiteError from error
    try:
        yield saver
    except BaseException as graph_error:
        try:
            await saver_context.__aexit__(type(graph_error), graph_error, graph_error.__traceback__)
        except sqlite3.Error as error:
            raise _TaskGraphSQLiteError from error
        raise
    else:
        try:
            await saver_context.__aexit__(None, None, None)
        except sqlite3.Error as error:
            raise _TaskGraphSQLiteError from error


class FixtureTaskOutput(ContractModel):
    """One fixture result file that stands in for a provider-produced artifact."""

    model_config = ConfigDict(ser_json_bytes="base64", val_json_bytes="base64")

    record: ArtifactRecord
    content: bytes = Field(strict=True)


class FixtureTaskSpec(ContractModel):
    """Every durable input of one fixture Task path; recovery requires the exact inputs."""

    test_only: Literal[True]
    project: ProjectDefinition
    snapshot: ConfigurationSnapshot
    task: TaskRecord
    evaluation_plan: FixtureEvaluationPlan
    run: ExecutionBundle
    invocation_plan: ProviderInvocationPlan
    attached_at: AwareUtcTimestamp
    outputs: tuple[FixtureTaskOutput, ...] = Field(min_length=1, max_length=_MAX_OUTPUTS)
    report_artifact_id: OpaqueId
    evaluated_at: AwareUtcTimestamp
    report_created_at: AwareUtcTimestamp
    # Omitted from every serialization at the default, so specs, digests and retained originals
    # written before this field existed stay byte-identical.
    fixture_scenario: FixtureScenario = Field(
        default=DEFAULT_FIXTURE_SCENARIO,
        exclude_if=lambda value: value == DEFAULT_FIXTURE_SCENARIO,
    )

    @field_validator("test_only", mode="before")
    @classmethod
    def require_literal_boolean(cls, value: object) -> object:
        if type(value) is not bool or value is not True:
            raise ValueError("test_only must be the boolean true")
        return value

    @model_validator(mode="after")
    def validate_spec(self) -> FixtureTaskSpec:
        task = self.task
        bundle = self.run
        scope = bundle.run.scope
        if self.snapshot.project != self.project:
            raise ValueError("snapshot must embed the spec Project revision")
        if task.project_id != self.project.project_id or task.snapshot_id != (
            self.snapshot.snapshot_id
        ):
            raise ValueError("Task must belong to the spec Project and snapshot")
        if (
            task.state != "PENDING"
            or task.finished_at is not None
            or task.result_artifact_refs
            or task.validation_artifact_refs
        ):
            raise ValueError("the spec Task must be a clean PENDING creation")
        if bundle.snapshot != self.snapshot:
            raise ValueError("Run bundle must embed the spec snapshot")
        if immutable_task_inputs(bundle.task) != immutable_task_inputs(task):
            raise ValueError("Run bundle Task must carry the spec Task inputs")
        if (
            bundle.run.state != "PENDING"
            or bundle.run.checkpoint_ref is not None
            or bundle.run.finished_at is not None
            or bundle.artifacts
        ):
            raise ValueError("the spec Run bundle must be an initial PENDING bundle")
        if len(bundle.steps) != 1 or len(bundle.attempts) != 1:
            raise ValueError("the spec Run bundle must hold exactly one Step and one Attempt")
        plan = self.invocation_plan
        if plan.request.scope != scope:
            raise ValueError("invocation plan must belong to the spec Run")
        try:
            validate_request_lineage(plan.request, bundle.snapshot, bundle.attempts[0])
        except (ValueError, TypeError) as error:
            raise ValueError("invocation plan does not match the spec Attempt") from error
        journaled = {item.intent.action_id: item.intent for item in bundle.actions}
        if any(journaled.get(item.action_id) != item for item in plan.actions):
            raise ValueError("invocation plan holds an ActionIntent absent from the Run bundle")

        references: list[ArtifactReference] = []
        for output in self.outputs:
            record = output.record
            digest = hashlib.sha256(output.content).hexdigest()
            if (
                record.scope != scope
                or record.content_sha256 != digest
                or record.byte_count != len(output.content)
                or record.locator != artifact_locator(digest)
            ):
                raise ValueError("output record does not match its bytes and the spec Run")
            if record.created_at < bundle.run.created_at:
                raise ValueError("output records cannot precede the Run")
            references.append(ArtifactReference(artifact_id=record.artifact_id, scope=scope))
        identifiers = [reference.artifact_id for reference in references]
        if len(set(identifiers)) != len(identifiers) or self.report_artifact_id in identifiers:
            raise ValueError("artifact IDs must be unique across outputs and the report")

        pinned = TaskRecord.model_validate(
            {**task.model_dump(mode="python"), "result_artifact_refs": references}
        )
        try:
            input_digest = task_evaluation_input_sha256(pinned)
        except EvaluationValidationError as error:
            raise ValueError("spec Task inputs cannot be evaluated") from error
        if self.evaluation_plan.task_input_sha256 != input_digest:
            raise ValueError("evaluation plan must pin the Task inputs with the declared outputs")
        expected = set(references)
        planned = [item.reference for item in self.evaluation_plan.expectations]
        if len(planned) != len(task.acceptance_criteria) or set(planned) != expected:
            raise ValueError("evaluation plan must check each output once per acceptance criterion")

        if self.attached_at < task.updated_at:
            raise ValueError("attach time cannot precede the Task creation")
        latest = max([self.attached_at, *(item.record.created_at for item in self.outputs)])
        if self.evaluated_at < latest:
            raise ValueError("evaluation time cannot precede the attach time or an output")
        if self.report_created_at < self.evaluated_at:
            raise ValueError("report time cannot precede the evaluation time")
        return self

    @property
    def key(self) -> TaskKey:
        return TaskKey(project_id=self.task.project_id, task_id=self.task.task_id)

    @property
    def scope(self) -> RunScope:
        return self.run.run.scope

    @property
    def digest(self) -> str:
        return _digest_json(self.model_dump(mode="json"))


class FixtureTaskObservation(ContractModel):
    """Immutable result of one runner invocation; never a Task acceptance decision."""

    spec_digest: str = Field(strict=True, pattern=r"^[0-9a-f]{64}$")
    status: FixtureTaskStatus
    task_state: ClosedTaskState | None = None
    task_storage_revision: int | None = Field(default=None, strict=True, gt=0)
    run_storage_revision: int | None = Field(default=None, strict=True, gt=0)

    @model_validator(mode="after")
    def validate_observation(self) -> FixtureTaskObservation:
        revisions = (self.task_storage_revision, self.run_storage_revision)
        if self.status == "BUSY":
            if self.task_state is not None or any(item is not None for item in revisions):
                raise ValueError("a busy observation carries no store facts")
        elif any(item is None for item in revisions):
            raise ValueError("an observation requires Task and Run storage revisions")
        if (self.status == "CLOSED") != (self.task_state is not None):
            raise ValueError("only a closed observation carries a terminal Task state")
        return self


class _TaskGraphState(TypedDict, total=False):
    spec_digest: str
    step: str
    stop: str
    route: str


@dataclass(frozen=True)
class _Context:
    spec: FixtureTaskSpec
    digest: str
    driver: OfflineRunDriver
    task_store: SQLiteTaskStore
    content_store: SQLiteArtifactContentStore
    adapter: ProviderAdapter | None
    authorizer: ActionAuthorizer | None
    cancellation: asyncio.Event | None

    @property
    def execution_store(self) -> SQLiteExecutionStore:
        return self.driver.execution_store

    @property
    def invocation_store(self) -> SQLiteProviderInvocationStore:
        return self.driver.invocation_store

    def stores(self) -> dict[str, Any]:
        return {
            "task_key": self.spec.key,
            "task_store": self.task_store,
            "execution_store": self.execution_store,
            "content_store": self.content_store,
            "invocation_history": self.invocation_store,
        }


async def run_fixture_task(
    spec: FixtureTaskSpec,
    state_directory: Path,
    adapter: ProviderAdapter | None,
    *,
    authorizer: ActionAuthorizer | None = None,
    cancellation: asyncio.Event | None = None,
    fixture_test_only: bool = False,
) -> FixtureTaskObservation:
    """Run or recover one fixture Task path to closure, or stop at a typed boundary."""
    if fixture_test_only is not True:
        raise EvaluationValidationError("fixture Task graph requires explicit test-only opt-in")
    valid = _validate_spec(spec)
    _require_past_timestamps(valid)
    if not isinstance(state_directory, Path):
        raise TypeError("state_directory must be an explicit pathlib.Path")
    if cancellation is not None and not isinstance(cancellation, asyncio.Event):
        raise TypeError("cancellation must be an asyncio.Event or None")
    try:
        root = state_directory.resolve(strict=True)
    except OSError as error:
        raise ValueError("state_directory must be an existing directory") from error
    if not root.is_dir():
        raise ValueError("state_directory must be an existing directory")

    digest = valid.digest
    try:
        with _root_lock(root, _RUNNER_LOCK_NAME):
            cooperative_cancel = asyncio.Event()

            async def owned_run() -> FixtureTaskObservation:
                monitor: asyncio.Task[None] | None = None
                if cancellation is not None:
                    if cancellation.is_set():
                        cooperative_cancel.set()
                    else:
                        monitor = asyncio.create_task(
                            _relay_cancellation(cancellation, cooperative_cancel)
                        )
                try:
                    return await _run_locked(
                        valid, digest, root, adapter, authorizer, cooperative_cancel
                    )
                finally:
                    if monitor is not None:
                        monitor.cancel()
                        await _drain_owned_task(monitor)

            worker = asyncio.create_task(owned_run())
            try:
                return await asyncio.shield(worker)
            except asyncio.CancelledError:
                cooperative_cancel.set()
                await _drain_owned_task(worker)
                raise
    except DriverBusyError:
        return FixtureTaskObservation(spec_digest=digest, status="BUSY")


def _validate_spec(spec: FixtureTaskSpec) -> FixtureTaskSpec:
    if not isinstance(spec, FixtureTaskSpec):
        raise TypeError("spec must be a FixtureTaskSpec")
    try:
        return FixtureTaskSpec.model_validate_json(spec.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("spec is not a valid FixtureTaskSpec") from error


def _require_past_timestamps(spec: FixtureTaskSpec) -> None:
    now = datetime.now(UTC)
    stamps = [
        spec.attached_at,
        spec.evaluated_at,
        spec.report_created_at,
        *(item.record.created_at for item in spec.outputs),
    ]
    if any(stamp > now for stamp in stamps):
        raise ValueError("spec timestamps must not be in the future")


async def _run_locked(
    spec: FixtureTaskSpec,
    digest: str,
    root: Path,
    adapter: ProviderAdapter | None,
    authorizer: ActionAuthorizer | None,
    cancellation: asyncio.Event | None,
) -> FixtureTaskObservation:
    paths = {
        "tasks": root / _TASKS_NAME,
        "artifacts": root / _ARTIFACTS_NAME,
        "task_graph": root / _TASK_GRAPH_NAME,
    }
    _preflight_added_files(paths)
    driver = OfflineRunDriver(root, fixture_test_only=True)
    try:
        _initialize_graph_format(paths["task_graph"], _TASK_GRAPH_FORMAT)
    except sqlite3.Error as error:
        raise _saver_error(error) from error
    content_store = SQLiteArtifactContentStore(paths["artifacts"])
    task_store = SQLiteTaskStore(
        paths["tasks"],
        driver.configuration_store,
        driver.execution_store,
        invocation_history=driver.invocation_store,
        content_store=content_store,
    )
    context = _Context(
        spec=spec,
        digest=digest,
        driver=driver,
        task_store=task_store,
        content_store=content_store,
        adapter=adapter,
        authorizer=authorizer,
        cancellation=cancellation,
    )
    await asyncio.to_thread(_preflight_conflicts, context)

    with tracing_context(enabled=False, parent=False):
        try:
            stop = await _run_graph(context, paths["task_graph"])
        except _TaskGraphSQLiteError as error:
            cause = error.__cause__
            assert isinstance(cause, sqlite3.Error)
            raise _saver_error(cause) from cause
    if stop == "BUSY":
        return FixtureTaskObservation(spec_digest=digest, status="BUSY")
    return await asyncio.to_thread(_observe, context, stop)


def _preflight_added_files(paths: dict[str, Path]) -> None:
    for name, path in paths.items():
        if path.is_symlink():
            raise UnsupportedStorageFormat(f"{name} database path must not be a symbolic link")
        if path.exists() and not stat.S_ISREG(path.stat().st_mode):
            raise UnsupportedStorageFormat(f"{name} database path is not a regular file")
    if paths["task_graph"].exists():
        try:
            _preflight_graph_database(paths["task_graph"], _TASK_GRAPH_FORMAT)
        except UnsupportedStorageFormat as error:
            cause = error.__cause__
            if isinstance(cause, sqlite3.Error):
                raise _saver_error(cause) from cause
            raise
        except sqlite3.Error as error:
            raise _saver_error(error) from error


def _create_request(spec: FixtureTaskSpec, digest: str) -> TaskWriteRequest:
    return TaskWriteRequest(
        write_id=_write_id("ftc", digest),
        task=spec.task,
        current_run=None,
        evaluation_plan_sha256=spec.evaluation_plan.plan_sha256,
        reason=_CREATE_REASON,
        expected_revision=None,
    )


def _run_request(spec: FixtureTaskSpec, digest: str) -> ExecutionWriteRequest:
    return ExecutionWriteRequest(
        write_id=_write_id("ftr", digest), bundle=spec.run, expected_revision=None
    )


def _attach_request(spec: FixtureTaskSpec, digest: str) -> TaskWriteRequest:
    running = TaskRecord.model_validate(
        {**spec.task.model_dump(mode="python"), "state": "RUNNING", "updated_at": spec.attached_at}
    )
    return TaskWriteRequest(
        write_id=_write_id("fta", digest),
        task=running,
        current_run=spec.scope,
        evaluation_plan_sha256=spec.evaluation_plan.plan_sha256,
        reason=_ATTACH_REASON,
        expected_revision=1,
    )


def _write_id(prefix: str, digest: str) -> str:
    payload = f"{_ENCODING}:{prefix}:{digest}".encode("ascii")
    encoded = base64.b32encode(hashlib.sha256(payload).digest()).decode("ascii")
    return f"{prefix}.{encoded.rstrip('=').lower()}"


def _preflight_conflicts(context: _Context) -> None:
    """Read-only comparison of stored facts with the spec; any mismatch writes nothing."""
    spec = context.spec
    configuration = context.driver.configuration_store
    project = configuration.get_project_revision(
        spec.project.project_id, spec.project.config_revision
    )
    if project is not None and project != spec.project:
        raise FixtureTaskConflict("stored Project revision differs from the spec")
    snapshot = configuration.get_snapshot(spec.project.project_id, spec.snapshot.snapshot_id)
    if snapshot is not None and snapshot != spec.snapshot:
        raise FixtureTaskConflict("stored configuration snapshot differs from the spec")

    for revision, request in (
        (1, _create_request(spec, context.digest)),
        (2, _attach_request(spec, context.digest)),
    ):
        receipt = context.task_store.get_task_revision(spec.key, revision)
        if receipt is None:
            continue
        try:
            validate_task_write_receipt(request, receipt)
        except ValueError as error:
            raise FixtureTaskConflict(
                f"stored Task revision {revision} differs from the spec"
            ) from error

    run_receipt = context.execution_store.get_run_revision(spec.scope, 1)
    if run_receipt is not None:
        try:
            validate_execution_write_receipt(_run_request(spec, context.digest), run_receipt)
        except ValueError as error:
            raise FixtureTaskConflict("stored initial Run bundle differs from the spec") from error

    invocation = context.invocation_store.get_invocation(spec.invocation_plan.key)
    if invocation is not None and invocation.plan != spec.invocation_plan:
        raise FixtureTaskConflict("stored provider invocation plan differs from the spec")

    if project is None and spec.project.config_revision > 1:
        predecessor = configuration.get_project_revision(
            spec.project.project_id, spec.project.config_revision - 1
        )
        if predecessor is None:
            raise ValueError("the preceding Project revision must be stored before this spec")


async def _run_graph(context: _Context, graph_path: Path) -> str:
    config: RunnableConfig = {
        "configurable": {"thread_id": f"{_THREAD_PREFIX}{context.digest}", "checkpoint_ns": ""}
    }
    async with _open_task_graph_saver(graph_path) as saver:
        await saver.setup()
        try:
            _validate_graph_file(graph_path, _TASK_GRAPH_FORMAT)
        except UnsupportedStorageFormat as error:
            cause = error.__cause__
            if isinstance(cause, sqlite3.Error):
                raise _saver_error(cause) from cause
            raise
        except sqlite3.Error as error:
            raise _TaskGraphSQLiteError from error
        app = _build_graph(context).compile(checkpointer=saver)
        snapshot = await app.aget_state(config)
        values = getattr(snapshot, "values", None)
        if getattr(snapshot, "next", ()):
            _validate_resume_state(values, await saver.aget_tuple(config), context.digest)
            result = await app.ainvoke(None, config, durability="sync")
        else:
            fresh: _TaskGraphState = {
                "spec_digest": context.digest,
                "step": "",
                "stop": "",
                "route": "",
            }
            result = await app.ainvoke(fresh, config, durability="sync")
    _validate_graph_values(result, context.digest)
    stop = result.get("stop") if isinstance(result, dict) else None
    if not isinstance(stop, str) or stop not in _STOP_STATUSES:
        raise FixtureTaskInconsistent("task graph ended without a recognized stop status")
    return stop


def _validate_resume_state(values: object, latest: object, digest: str) -> None:
    """Validate pending graph state; an input checkpoint holds only the raw start input."""
    if values:
        _validate_graph_values(values, digest)
        return
    checkpoint = getattr(latest, "checkpoint", None)
    channels = checkpoint.get("channel_values") if isinstance(checkpoint, dict) else None
    start = channels.get("__start__") if isinstance(channels, dict) else None
    if not isinstance(start, dict):
        raise FixtureTaskInconsistent("task graph checkpoint holds no state and no start input")
    _validate_graph_values(start, digest)


def _validate_graph_values(values: object, digest: str) -> None:
    if not isinstance(values, dict):
        raise FixtureTaskInconsistent("task graph state is malformed")
    if set(values) - {"spec_digest", "step", "stop", "route"}:
        raise FixtureTaskInconsistent("task graph state has unsupported fields")
    if values.get("spec_digest") != digest:
        raise FixtureTaskInconsistent("task graph state belongs to another spec")
    step = values.get("step", "")
    stop = values.get("stop", "")
    route = values.get("route", "")
    if (
        step not in ("", *_NODE_NAMES)
        or (stop != "" and stop not in _STOP_STATUSES)
        or (route != "" and route not in _ROUTES)
    ):
        raise FixtureTaskInconsistent("task graph state holds an unsupported value")


def _check_input(state: _TaskGraphState, digest: str) -> None:
    if state.get("spec_digest") != digest:
        raise FixtureTaskInconsistent("task graph node input does not match the pinned spec")


def _build_graph(
    context: _Context,
) -> StateGraph[_TaskGraphState, _TaskGraphState, _TaskGraphState, _TaskGraphState]:
    graph: StateGraph[_TaskGraphState, _TaskGraphState, _TaskGraphState, _TaskGraphState] = (
        StateGraph(_TaskGraphState)
    )

    def sync_node(name: str, body: Any) -> Any:
        async def node(state: _TaskGraphState) -> _TaskGraphState:
            _check_input(state, context.digest)
            update: dict[str, str] | None = await asyncio.to_thread(body, context)
            output: _TaskGraphState = {"step": name}
            if update:
                output.update(update)  # type: ignore[typeddict-item]
            return output

        return node

    async def execute(state: _TaskGraphState) -> _TaskGraphState:
        _check_input(state, context.digest)
        return await _execute(context)

    graph.add_node("configure", sync_node("configure", _configure))
    graph.add_node("create_task", sync_node("create_task", _create_task))
    graph.add_node("prepare_run", sync_node("prepare_run", _prepare_run))
    graph.add_node("attach", sync_node("attach", _attach))
    graph.add_node("execute", execute)
    graph.add_node("publish_results", sync_node("publish_results", _publish_results))
    graph.add_node("evaluate_and_report", sync_node("evaluate_and_report", _evaluate_and_report))
    graph.add_node("project", sync_node("project", _project))
    graph.add_node("close", sync_node("close", _close))

    graph.add_edge(START, "configure")
    graph.add_edge("configure", "create_task")
    graph.add_edge("create_task", "prepare_run")
    graph.add_edge("prepare_run", "attach")
    graph.add_edge("attach", "execute")
    graph.add_conditional_edges(
        "execute",
        _route_after_execute,
        {"publish_results": "publish_results", "project": "project", END: END},
    )
    graph.add_edge("publish_results", "evaluate_and_report")
    graph.add_edge("evaluate_and_report", "project")
    graph.add_conditional_edges("project", _route_after_project, {"close": "close", END: END})
    graph.add_edge("close", END)
    return graph


def _route_after_execute(state: _TaskGraphState) -> str:
    if state.get("stop"):
        return END
    route = state.get("route", "")
    if route not in _ROUTES:
        raise FixtureTaskInconsistent("execute finished without a continuation route")
    return route


def _route_after_project(state: _TaskGraphState) -> str:
    return END if state.get("stop") else "close"


def _configure(context: _Context) -> None:
    spec = context.spec
    configuration = context.driver.configuration_store
    revision = spec.project.config_revision
    configuration.save_project_revision(spec.project, None if revision == 1 else revision - 1)
    configuration.save_snapshot(spec.snapshot)


def _create_task(context: _Context) -> None:
    request = _create_request(context.spec, context.digest)
    receipt = context.task_store.write_task(request)
    validate_task_write_receipt(request, receipt)


def _prepare_run(context: _Context) -> None:
    request = _run_request(context.spec, context.digest)
    receipt = context.execution_store.write_run_bundle(request)
    validate_execution_write_receipt(request, receipt)


def _attach(context: _Context) -> None:
    request = _attach_request(context.spec, context.digest)
    receipt = context.task_store.write_task(request)
    validate_task_write_receipt(request, receipt)


async def _execute(context: _Context) -> _TaskGraphState:
    spec = context.spec
    try:
        # A fresh context: the outer node's runnable configuration and checkpoint identity
        # must not reach the bridge's own graph.
        observation = await asyncio.create_task(
            context.driver.run(
                spec.invocation_plan,
                context.adapter,
                authorizer=context.authorizer,
                cancellation=context.cancellation,
            ),
            context=contextvars.Context(),
        )
    except DriverBusyError:
        return {"step": "execute", "stop": "BUSY", "route": ""}
    if observation.status == "NEEDS_RECONCILIATION":
        return {"step": "execute", "stop": "WAITING_RECONCILIATION", "route": ""}
    if observation.status == "CANCELLED_BEFORE_DISPATCH":
        return {"step": "execute", "stop": "CANCELLED_BEFORE_DISPATCH", "route": ""}
    route = await asyncio.to_thread(_receipt_route, context, observation)
    if route is None:
        return {"step": "execute", "stop": "WAITING_RECONCILIATION", "route": ""}
    return {"step": "execute", "stop": "", "route": route}


def _receipt_route(context: _Context, observation: OfflineRunObservation) -> str | None:
    """Return the continuation for a retained receipt, or None when it is not settled."""
    record = context.invocation_store.get_invocation(context.spec.invocation_plan.key)
    if record is None or record.receipt is None or observation.receipt is None:
        raise FixtureTaskInconsistent("the bridge reported a receipt that the journal lacks")
    if record.receipt.fingerprint != observation.receipt.fingerprint:
        raise FixtureTaskInconsistent("the bridge receipt differs from the journal receipt")
    if not is_settled_known_outcome(record):
        return None
    result = record.receipt.response.exchange.result
    assert result is not None
    return "publish_results" if result.outcome == "SUCCEEDED" else "project"


def _publish_results(context: _Context) -> None:
    for output in context.spec.outputs:
        publish_result_artifact(output.record, output.content, **context.stores())


def _evaluate_and_report(context: _Context) -> None:
    spec = context.spec
    head = context.task_store.get_task(spec.key)
    if head is None:
        raise FixtureTaskInconsistent("Task disappeared before evaluation")
    reference = ArtifactReference(artifact_id=spec.report_artifact_id, scope=spec.scope)
    if reference in head.task.validation_artifact_refs:
        # Re-evaluation after the report write would violate the evaluator chronology.
        return
    report = evaluate_fixture_task(
        head.task,
        spec.evaluation_plan,
        context.execution_store,
        context.content_store,
        evaluated_at=spec.evaluated_at,
        fixture_test_only=True,
    )
    publish_evaluation_report(
        report,
        artifact_id=spec.report_artifact_id,
        created_at=spec.report_created_at,
        fixture_test_only=True,
        **context.stores(),
    )


def _project(context: _Context) -> dict[str, str] | None:
    projection = project_terminal_run(
        context.spec.scope,
        execution_store=context.execution_store,
        invocation_history=context.invocation_store,
        task_store=context.task_store,
    )
    if projection.status == "NEEDS_RECONCILIATION":
        return {"stop": "WAITING_RECONCILIATION"}
    return None


def _close(context: _Context) -> dict[str, str]:
    close_task(
        context.spec.key,
        task_store=context.task_store,
        execution_store=context.execution_store,
        invocation_history=context.invocation_store,
        content_store=context.content_store,
        fixture_test_only=True,
    )
    return {"stop": "CLOSED"}


def _observe(context: _Context, stop: str) -> FixtureTaskObservation:
    """Read the final revisions from the stores; graph state never carries them."""
    spec = context.spec
    head = context.task_store.get_task(spec.key)
    run = context.execution_store.get_run_bundle(spec.scope)
    if head is None or run is None:
        raise StorageCorruptionError("Task or Run disappeared after the graph finished")
    task_state: ClosedTaskState | None = None
    if stop == "CLOSED":
        state = head.task.state
        if state not in _TERMINAL_TASK_STATES:
            raise FixtureTaskInconsistent("the graph closed but the Task is not terminal")
        task_state = state  # type: ignore[assignment]
    return FixtureTaskObservation(
        spec_digest=context.digest,
        status=stop,  # type: ignore[arg-type]
        task_state=task_state,
        task_storage_revision=head.storage_revision,
        run_storage_revision=run.storage_revision,
    )


def _saver_error(error: sqlite3.Error) -> Exception:
    message = str(error).lower()
    code = getattr(error, "sqlite_errorcode", None)
    if (code is not None and code & 0xFF == sqlite3.SQLITE_FULL) or (
        message.strip() == "database or disk is full"
    ):
        return StorageUnavailable("task graph database is busy or unavailable")
    if "not a database" in message:
        return UnsupportedStorageFormat("task graph file is not a supported SQLite database")
    if any(
        part in message
        for part in (
            "locked",
            "busy",
            "timeout",
            "unable to open",
            "readonly",
            "read-only",
            "permission denied",
            "disk i/o",
        )
    ):
        return StorageUnavailable("task graph database is busy or unavailable")
    return StorageCorruptionError("task graph database operation failed")


__all__ = [
    "FixtureTaskConflict",
    "FixtureTaskError",
    "FixtureTaskInconsistent",
    "FixtureTaskObservation",
    "FixtureTaskOutput",
    "FixtureTaskSpec",
    "run_fixture_task",
]
