"""Minimal local Control Plane bootstrap with honest development status."""

from importlib import resources

from fastapi import FastAPI
from fastapi.responses import RedirectResponse, Response

app = FastAPI(
    title="Agent Harness Control Plane",
    description=(
        "Local development Control Plane with a dependency-free UI shell and health endpoint. "
        "Product Runtime, project/task APIs, execution controls, and provider integration are "
        "not connected."
    ),
    version="0.1.0.dev0",
)


@app.get("/health", tags=["development"])
async def health() -> dict[str, object]:
    """Report process liveness and the current product implementation boundary."""
    return {
        "status": "ok",
        "service": "agent-harness-control-plane",
        "product_runtime": {"available": False, "status": "not_implemented"},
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
