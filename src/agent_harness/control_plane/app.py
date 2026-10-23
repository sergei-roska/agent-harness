"""Minimal local Control Plane bootstrap with honest development status."""

from fastapi import FastAPI
from fastapi.responses import RedirectResponse

app = FastAPI(
    title="Agent Harness Control Plane",
    description=(
        "Local development bootstrap only. The product Runtime, task execution, UI, and provider "
        "integration are not implemented."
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
    """Send local visitors to the technical API documentation."""
    return RedirectResponse(url="/docs", status_code=307)
