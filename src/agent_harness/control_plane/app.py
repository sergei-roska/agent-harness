"""Minimal local Control Plane bootstrap with honest development status."""

from importlib import resources
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse, Response

from agent_harness.control_plane.fixture_api import install_api
from agent_harness.control_plane.fixture_service import (
    CancellationPort,
    FixtureApplicationService,
)
from agent_harness.control_plane.product_api import (
    ProductTaskSubmissionService,
    install_product_api,
)
from agent_harness.core.fixture_scenario import FixtureScenario

_DESCRIPTION = (
    "Local development Control Plane with a dependency-free UI shell and health endpoint. "
    "Product API routes require an explicitly composed existing Product root and provide Task "
    "reads/queues plus explicit Runtime START/STOP commands. Product START defaults to "
    "FIXED_FAKE_V1; "
    "CODEX_PROCESS_BOUND_V1 requires explicit live selection and can dispatch Tasks. Ordinary "
    "status reads start no provider. With a fixture root the protected /api/v1 routes drive the "
    "offline test-only fixture Runtime."
)


def create_app(
    fixture_root: Path | None,
    *,
    port: int | None = None,
    enabled_scenarios: tuple[FixtureScenario, ...] = ("SUCCESS",),
    cancellations: CancellationPort | None = None,
    product_task_submission_service: ProductTaskSubmissionService | None = None,
) -> FastAPI:
    """Build the Control Plane; an explicit fixture root enables the offline fixture API.

    The root is provisioned when absent and validated when present, once, here. `port` is the
    bound loopback port that /api requests must name in their Host header; without it any loopback
    port is accepted.
    """
    service = (
        None
        if fixture_root is None
        else FixtureApplicationService.provision(
            fixture_root,
            fixture_test_only=True,
            enabled_scenarios=enabled_scenarios,
            cancellations=cancellations,
        )
    )
    application = FastAPI(
        title="Agent Harness Control Plane", description=_DESCRIPTION, version="0.1.0.dev0"
    )
    install_api(application, service, port=port)
    install_product_api(application, product_task_submission_service)
    _install_shell(application)
    return application


def _install_shell(app: FastAPI) -> None:
    @app.get("/health", tags=["development"])
    async def health() -> dict[str, object]:
        """Report process liveness and whether Product API commands are composed."""
        product_configured = app.state.product_task_submission_service is not None
        return {
            "status": "ok",
            "service": "agent-harness-control-plane",
            "product_runtime": {
                "available": product_configured,
                "status": "commands_configured" if product_configured else "not_configured",
            },
        }

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        """Send local visitors to the product shell."""
        return RedirectResponse(url="/ui/", status_code=307)

    @app.get("/ui", include_in_schema=False)
    async def ui_root() -> RedirectResponse:
        """Normalize the shell URL so package-owned assets resolve consistently."""
        return RedirectResponse(url="/ui/", status_code=307)

    def _ui_asset(name: str, media_type: str) -> Response:
        content = resources.files(__package__).joinpath("web", name).read_bytes()
        return Response(
            content=content,
            media_type=media_type,
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/ui/", include_in_schema=False)
    async def ui_index() -> Response:
        """Serve the package-owned UI entry point."""
        return _ui_asset("index.html", "text/html")

    @app.get("/ui/styles.css", include_in_schema=False)
    async def ui_styles() -> Response:
        """Serve the package-owned UI stylesheet."""
        return _ui_asset("styles.css", "text/css")

    @app.get("/ui/app.js", include_in_schema=False)
    async def ui_script() -> Response:
        """Serve the package-owned UI behavior."""
        return _ui_asset("app.js", "text/javascript")


app = create_app(None)
