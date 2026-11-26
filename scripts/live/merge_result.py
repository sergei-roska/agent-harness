"""Merge the approved result of one completed Product Task into a local repository branch.

Usage: merge_result.py TASK_ID [--repo PATH] [--branch NAME] [--dry-run]
Environment: ROOT, RUNTIME_ID, BINDING (as for api.py).

The Task must be COMPLETED. The merged commit is the head commit of its latest result artifact
(`artifact.result.rework.N` with the highest N, else `artifact.result`), read through the same
verified artifact route the UI uses. The commit is fetched from the Project repository (the
Harness clone named in the Project repository settings) and merged with --no-ff into the
checked-out branch of --repo (default: the current directory), which must be clean and on
--branch (default: develop). Nothing is pushed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import httpx

from agent_harness.control_plane.app import create_app
from agent_harness.control_plane.product_api import (
    PinnedProductTaskSnapshotSelector,
    ProductTaskSnapshotBinding,
    open_existing_product_task_submission_service,
)

_REWORK = re.compile(r"^artifact\.result\.rework\.([1-9][0-9]*)$")


async def _get(path: str) -> tuple[int, object]:
    project_id, revision, snapshot_id = os.environ["BINDING"].split(":")
    selector = PinnedProductTaskSnapshotSelector(
        (
            ProductTaskSnapshotBinding(
                project_id=project_id, project_revision=int(revision), snapshot_id=snapshot_id
            ),
        )
    )
    service = open_existing_product_task_submission_service(
        Path(os.environ["ROOT"]), os.environ["RUNTIME_ID"], snapshot_selector=selector
    )
    app = create_app(
        None, port=8000, enabled_scenarios=("SUCCESS",), product_task_submission_service=service
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        response = await client.get(path, headers={"X-Agent-Harness": "1"})
    return response.status_code, response.json()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _repository_path(project_id: str) -> Path:
    request = Path(os.environ["ROOT"]).parent / "live-requests" / ".merge-repo-read.json"
    request.write_text(json.dumps({"project_id": project_id}), encoding="ascii")
    try:
        output = subprocess.run(
            [
                sys.executable,
                "-I",
                "-m",
                "agent_harness.control_plane.operator",
                "--state-root",
                os.environ["ROOT"],
                "--runtime-id",
                os.environ["RUNTIME_ID"],
                "product-repository-read",
                "--input",
                str(request),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    finally:
        request.unlink(missing_ok=True)
    return Path(json.loads(output)["data"]["repository_path"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("task_id")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--branch", default="develop")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    project_id = os.environ["BINDING"].split(":")[0]
    base = f"/api/v1/product/projects/{project_id}/tasks/{args.task_id}"

    status, detail = asyncio.run(_get(base))
    if status != 200 or not isinstance(detail, dict):
        raise SystemExit(f"Task read failed with HTTP {status}")
    state = (detail.get("task") or {}).get("state")
    if state != "COMPLETED":
        raise SystemExit(f"Task is {state}, not COMPLETED; approve it first")
    ids = [item["artifact_id"] for item in detail.get("artifacts") or []]
    reworks = sorted(
        (int(match.group(1)), artifact_id)
        for artifact_id in ids
        if (match := _REWORK.match(artifact_id))
    )
    artifact_id = reworks[-1][1] if reworks else "artifact.result"
    if artifact_id not in ids:
        raise SystemExit("Task has no result artifact")
    status, report = asyncio.run(_get(f"{base}/artifacts/{artifact_id}"))
    if status != 200 or not isinstance(report, dict):
        raise SystemExit(f"Result read failed with HTTP {status}")
    head = report["head_commit_id"]

    repo = Path(args.repo).resolve()
    if _git(repo, "rev-parse", "--abbrev-ref", "HEAD") != args.branch:
        raise SystemExit(f"{repo} is not on {args.branch}")
    if _git(repo, "status", "--porcelain", "--untracked-files=no"):
        raise SystemExit(f"{repo} has uncommitted changes")
    source = _repository_path(project_id)
    print(f"{args.task_id}: {artifact_id} head {head} from {source}")
    if args.dry_run:
        return 0
    _git(repo, "fetch", "-q", str(source), head)
    _git(repo, "merge", "-q", "--no-ff", head, "-m", f"Merge Product Task {args.task_id}")
    print(_git(repo, "log", "--oneline", "-1"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
