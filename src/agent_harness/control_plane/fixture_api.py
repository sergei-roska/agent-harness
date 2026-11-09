"""Protected loopback JSON API over the fixture application service.

Every /api request must carry a loopback Host that matches the bound authority. Non-GET requests
must also send `Content-Type: application/json`, the custom `X-Agent-Harness: 1` header and no
foreign Origin. No CORS header is ever emitted. Errors use fixed messages without paths, tokens
or tracebacks.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Annotated, Any, Final

from fastapi import APIRouter, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from starlette.concurrency import run_in_threadpool

from agent_harness.contracts.common import OpaqueId
from agent_harness.control_plane.fixture_service import (
    MAX_GOAL_CHARS,
    MAX_TEXT_CHARS,
    FixtureApplicationService,
    ServiceError,
)

API_PREFIX: Final = "/api/v1"
REQUEST_HEADER: Final = b"x-agent-harness"
MAX_BODY_BYTES: Final = 131_072
_SAFE_VALIDATION_FIELDS: Final = frozenset(
    {
        "name",
        "instructions",
        "project_role_instructions",
        "agent_instructions",
        "project_id",
        "expected_revision",
        "expected_project_revision",
        "goal",
        "acceptance_criteria",
        "constraints",
        "scenario",
        "client_request_id",
        "revision",
        "limit",
        "before_sequence",
        "submission_id",
    }
)
NOT_CONFIGURED_MESSAGE: Final = "fixture runtime not configured"
_LOOPBACK_NAMES: Final = ("127.0.0.1", "localhost")
_HOST_PORT = re.compile(r"^(?P<name>[a-z0-9.]+):(?P<port>[0-9]{1,5})$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def error_response(
    status: int, code: str, message: str, extra: dict[str, Any] | None = None
) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": message, **(extra or {})}},
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


class ApiProtectionMiddleware:
    """Host, Origin, header, content-type and body-size protection for /api requests."""

    def __init__(self, app: ASGIApp, *, port: int | None = None) -> None:
        self._app = app
        self._port = port

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] != "http" or not (path == "/api" or path.startswith("/api/")):
            await self._app(scope, receive, send)
            return
        headers: list[tuple[bytes, bytes]] = list(scope.get("headers", ()))
        hosts = [value for name, value in headers if name == b"host"]
        if len(hosts) != 1 or not self._host_allowed(hosts[0]):
            await error_response(403, "forbidden_host", "the Host header is not allowed")(
                scope, receive, send
            )
            return
        method = scope.get("method", "GET")
        if method in ("GET", "HEAD"):
            await self._app(scope, receive, send)
            return
        refusal = self._write_refusal(headers, hosts[0])
        if refusal is not None:
            await refusal(scope, receive, send)
            return
        body = await self._bounded_body(receive)
        if body is None:
            await error_response(413, "body_too_large", "the request body is too large")(
                scope, receive, send
            )
            return
        replayed = False

        async def replay() -> MutableMapping[str, Any]:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self._app(scope, replay, send)

    def _host_allowed(self, raw: bytes) -> bool:
        try:
            host = raw.decode("ascii").lower()
        except UnicodeDecodeError:
            return False
        match = _HOST_PORT.fullmatch(host)
        if match is None or match["name"] not in _LOOPBACK_NAMES:
            return False
        port = int(match["port"])
        if not 1 <= port <= 65535:
            return False
        return self._port is None or port == self._port

    def _write_refusal(
        self, headers: list[tuple[bytes, bytes]], host: bytes
    ) -> JSONResponse | None:
        values: dict[bytes, list[bytes]] = {}
        for name, value in headers:
            values.setdefault(name, []).append(value)
        origins = values.get(b"origin", [])
        if len(origins) > 1 or (
            origins
            and origins[0].decode("latin-1").lower() != f"http://{host.decode('ascii').lower()}"
        ):
            return error_response(403, "forbidden_origin", "the Origin header is not allowed")
        fetch_site = values.get(b"sec-fetch-site", [])
        if fetch_site and fetch_site[0].decode("latin-1").lower() not in ("same-origin", "none"):
            return error_response(403, "forbidden_origin", "cross-site requests are not allowed")
        marker = values.get(REQUEST_HEADER, [])
        if len(marker) != 1 or marker[0] != b"1":
            return error_response(
                403, "missing_request_header", "the X-Agent-Harness request header is required"
            )
        content_types = values.get(b"content-type", [])
        if len(content_types) != 1 or not _is_json(content_types[0]):
            return error_response(
                415, "unsupported_content_type", "the content type must be application/json"
            )
        lengths = values.get(b"content-length", [])
        if lengths and (len(lengths) > 1 or not lengths[0].isdigit()):
            return error_response(400, "invalid_request", "the content length is invalid")
        if lengths and int(lengths[0]) > MAX_BODY_BYTES:
            return error_response(413, "body_too_large", "the request body is too large")
        return None

    @staticmethod
    async def _bounded_body(receive: Receive) -> bytes | None:
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return bytes(body)
            body.extend(message.get("body", b""))
            if len(body) > MAX_BODY_BYTES:
                return None
            if not message.get("more_body", False):
                return bytes(body)


def _is_json(raw: bytes) -> bool:
    try:
        text = raw.decode("ascii").lower()
    except UnicodeDecodeError:
        return False
    media, _, parameters = text.partition(";")
    if media.strip() != "application/json":
        return False
    parameters = parameters.strip().replace(" ", "")
    return parameters in ("", "charset=utf-8")


def _no_control(value: str | None) -> str | None:
    if value is not None and _CONTROL.search(value):
        raise ValueError("control characters are not allowed")
    return value


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


_Name = Annotated[str, StringConstraints(min_length=1, max_length=128)]


class _ProjectFields(_Body):
    name: _Name
    instructions: str = Field(default="", max_length=MAX_TEXT_CHARS)
    project_role_instructions: str | None = Field(default=None, max_length=MAX_TEXT_CHARS)
    agent_instructions: str | None = Field(default=None, max_length=MAX_TEXT_CHARS)

    @field_validator(
        "name", "instructions", "project_role_instructions", "agent_instructions", mode="after"
    )
    @classmethod
    def _check_text(cls, value: str | None) -> str | None:
        return _no_control(value)


class CreateProjectBody(_ProjectFields):
    project_id: OpaqueId | None = None


class ReviseProjectBody(_ProjectFields):
    expected_revision: int = Field(ge=1)


class SubmitTaskBody(_Body):
    expected_revision: int = Field(ge=1)
    goal: str = Field(min_length=1, max_length=MAX_GOAL_CHARS)
    scenario: str = Field(default="SUCCESS", max_length=32)
    client_request_id: OpaqueId

    @field_validator("goal", mode="after")
    @classmethod
    def _check_goal(cls, value: str) -> str:
        checked = _no_control(value)
        assert checked is not None
        if not checked.strip():
            raise ValueError("goal must not be blank")
        return checked


def _service(request: Request) -> FixtureApplicationService:
    service: FixtureApplicationService | None = request.app.state.fixture_service
    if service is None:
        raise ServiceError(503, "fixture_runtime_not_configured", NOT_CONFIGURED_MESSAGE)
    return service


def build_router() -> APIRouter:
    router = APIRouter(prefix=API_PREFIX, tags=["fixture-api"])

    @router.get("/status")
    async def status(request: Request) -> dict[str, Any]:
        service: FixtureApplicationService | None = request.app.state.fixture_service
        body: dict[str, Any] = {
            "service": "agent-harness-control-plane",
            "status": "ok",
            "fixture_runtime_configured": service is not None,
            "test_only": True,
            "runtime": None,
        }
        if service is None:
            return body
        body["enabled_scenarios"] = list(service.enabled_scenarios)
        try:
            body["runtime"] = await run_in_threadpool(service.runtime_status)
        except ServiceError as error:
            body["runtime_error"] = {"code": error.code, "message": error.message}
        return body

    @router.get("/projects")
    async def list_projects(request: Request) -> dict[str, Any]:
        return await run_in_threadpool(_service(request).list_projects)

    @router.post("/projects", status_code=201)
    async def create_project(request: Request, body: CreateProjectBody) -> dict[str, Any]:
        return await run_in_threadpool(
            lambda: _service(request).create_project(
                name=body.name,
                instructions=body.instructions,
                project_role_instructions=body.project_role_instructions,
                agent_instructions=body.agent_instructions,
                project_id=body.project_id,
            )
        )

    @router.get("/projects/{project_id}")
    async def get_project(request: Request, project_id: str) -> dict[str, Any]:
        return await run_in_threadpool(_service(request).get_project, project_id)

    @router.post("/projects/{project_id}/revisions", status_code=201)
    async def revise_project(
        request: Request, project_id: str, body: ReviseProjectBody
    ) -> dict[str, Any]:
        return await run_in_threadpool(
            lambda: _service(request).revise_project(
                project_id,
                expected_revision=body.expected_revision,
                name=body.name,
                instructions=body.instructions,
                project_role_instructions=body.project_role_instructions,
                agent_instructions=body.agent_instructions,
            )
        )

    @router.get("/projects/{project_id}/revisions/{revision}")
    async def get_revision(request: Request, project_id: str, revision: int) -> dict[str, Any]:
        if revision < 1:
            raise ServiceError(422, "invalid_request", "revision must be a positive integer")
        return await run_in_threadpool(_service(request).get_project_revision, project_id, revision)

    @router.get("/projects/{project_id}/preview")
    async def preview(
        request: Request,
        project_id: str,
        revision: Annotated[int | None, Query(ge=1)] = None,
        goal: Annotated[str, Query(max_length=MAX_GOAL_CHARS)] = "",
    ) -> dict[str, Any]:
        if _CONTROL.search(goal):
            raise ServiceError(422, "invalid_request", "goal must not contain control characters")
        return await run_in_threadpool(_service(request).preview, project_id, revision, goal)

    @router.post("/projects/{project_id}/tasks")
    async def submit_task(request: Request, project_id: str, body: SubmitTaskBody) -> JSONResponse:
        created, submission = await run_in_threadpool(
            lambda: _service(request).submit_task(
                project_id,
                expected_revision=body.expected_revision,
                goal=body.goal,
                scenario=body.scenario,
                client_request_id=body.client_request_id,
            )
        )
        return JSONResponse(
            {"created": created, "submission": submission}, status_code=201 if created else 200
        )

    @router.get("/projects/{project_id}/tasks")
    async def list_tasks(
        request: Request,
        project_id: str,
        limit: Annotated[int, Query(ge=1, le=64)] = 32,
        before_sequence: Annotated[int | None, Query(ge=1, le=1_000_000)] = None,
    ) -> dict[str, Any]:
        return await run_in_threadpool(
            lambda: _service(request).list_tasks(
                project_id, limit=limit, before_sequence=before_sequence
            )
        )

    @router.get("/projects/{project_id}/tasks/{submission_id}")
    async def get_task(request: Request, project_id: str, submission_id: str) -> dict[str, Any]:
        return await run_in_threadpool(_service(request).get_task, project_id, submission_id)

    @router.post("/projects/{project_id}/tasks/{submission_id}/cancel")
    async def cancel_task(request: Request, project_id: str, submission_id: str) -> JSONResponse:
        created, detail = await run_in_threadpool(
            _service(request).cancel_task, project_id, submission_id
        )
        return JSONResponse(
            {
                "created": created,
                "task": detail,
                "task_read": "OK" if detail is not None else "UNAVAILABLE",
            },
            status_code=202 if created else 200,
        )

    @router.get("/runtime")
    async def runtime(request: Request) -> dict[str, Any]:
        return await run_in_threadpool(_service(request).runtime_status)

    @router.post("/runtime/start")
    async def runtime_start(request: Request) -> JSONResponse:
        status, body = await run_in_threadpool(_service(request).runtime_start)
        return JSONResponse(body, status_code=status)

    @router.post("/runtime/stop")
    async def runtime_stop(request: Request) -> JSONResponse:
        status, body = await run_in_threadpool(_service(request).runtime_stop)
        return JSONResponse(body, status_code=status)

    return router


def install_api(
    app: FastAPI, service: FixtureApplicationService | None, *, port: int | None
) -> None:
    """Attach the protected /api/v1 routes, the fixed error handlers and the protection layer."""
    app.state.fixture_service = service
    app.include_router(build_router())
    app.add_middleware(ApiProtectionMiddleware, port=port)

    @app.exception_handler(ServiceError)
    async def service_error(request: Request, error: ServiceError) -> JSONResponse:
        return error_response(error.status, error.code, error.message, error.extra)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        fields = sorted(
            {
                str(part)
                for item in error.errors()
                for part in item.get("loc", ())[1:]
                if str(part) in _SAFE_VALIDATION_FIELDS
            }
        )
        return error_response(
            422,
            "invalid_request",
            "the request is invalid",
            {"fields": fields},
        )

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, error: Exception) -> JSONResponse:
        return error_response(500, "internal_error", "the request could not be completed")


__all__ = [
    "API_PREFIX",
    "ApiProtectionMiddleware",
    "NOT_CONFIGURED_MESSAGE",
    "build_router",
    "error_response",
    "install_api",
]
