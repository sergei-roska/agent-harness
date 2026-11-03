import json
import os
import shutil
import signal
import socket
import subprocess
import time
from pathlib import Path
from typing import cast
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from fastapi.testclient import TestClient

from agent_harness.control_plane.app import app
from agent_harness.core.fixture_scenario import FIXTURE_SCENARIOS

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "launcher.sh"
BASH = "/bin/bash"


def test_control_plane_reports_liveness_and_unavailable_runtime() -> None:
    with TestClient(app) as client:
        health = client.get("/health")
        docs = client.get("/docs")
        schema = client.get("/openapi.json")
        root = client.get("/", follow_redirects=False)

    assert health.status_code == 200
    assert health.json() == {
        "status": "ok",
        "service": "agent-harness-control-plane",
        "product_runtime": {"available": False, "status": "not_implemented"},
    }
    assert docs.status_code == 200
    assert "Swagger UI" in docs.text
    assert schema.status_code == 200
    assert "/health" in schema.json()["paths"]
    assert root.status_code == 307
    assert root.headers["location"] == "/ui/"


def test_help_and_invalid_arguments_do_not_invoke_uv(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    marker = tmp_path / "uv-was-called"
    fake_uv = fake_bin / "uv"
    fake_uv.write_text(f"#!/bin/sh\nprintf x > '{marker}'\n")
    fake_uv.chmod(0o755)
    env = {**os.environ, "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}"}

    help_result = subprocess.run(
        [BASH, str(LAUNCHER), "--help"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_result.returncode == 0
    assert "default: 8000" in help_result.stdout
    assert "UI is available at /ui/" in help_result.stdout
    assert "--fixture-root ABSOLUTE_PATH" in help_result.stdout
    assert not marker.exists()

    cases = [
        ["--port"],
        ["--port", "0"],
        ["--port", "65536"],
        ["--port", "1x"],
        ["--port", "999999999999999"],
        ["--unknown"],
        ["--fixture-root"],
        ["--fixture-root", ""],
        ["--fixture-root", "relative/path"],
        ["--fixture-root", "./state"],
        ["--port", "8000", "--fixture-root", "state"],
    ]
    for arguments in cases:
        result = subprocess.run(
            [BASH, str(LAUNCHER), *arguments],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 2, (arguments, result.stdout, result.stderr)
        assert not marker.exists()


def test_missing_uv_fails_before_sync(tmp_path: Path) -> None:
    result = subprocess.run(
        [BASH, str(LAUNCHER)],
        cwd=tmp_path,
        env={**os.environ, "PATH": str(tmp_path / "empty-path")},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 127
    assert "uv is required" in result.stderr


def _wait_for_health(port: int, process: subprocess.Popen[str]) -> dict[str, object]:
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + 30
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            output = process.stdout.read() if process.stdout else ""
            raise AssertionError(f"launcher exited early ({process.returncode}): {output}")
        try:
            with opener.open(f"http://127.0.0.1:{port}/health", timeout=1) as response:
                return cast(dict[str, object], json.loads(response.read()))
        except (OSError, URLError) as error:
            last_error = error
            time.sleep(0.1)
    raise AssertionError(f"launcher did not become healthy: {last_error}")


def test_launcher_starts_from_other_directory_and_shuts_down(tmp_path: Path) -> None:
    real_uv = shutil.which("uv")
    assert real_uv is not None
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    record = tmp_path / "uv-invocation.txt"
    wrapper = fake_bin / "uv"
    wrapper.write_text(
        "#!/bin/bash\n"
        'printf "ENV=%s\\n" "$UV_PROJECT_ENVIRONMENT" >> "$UV_LAUNCHER_RECORD"\n'
        'printf "ARG=%s\\n" "$@" >> "$UV_LAUNCHER_RECORD"\n'
        'exec "$REAL_UV" "$@"\n'
    )
    wrapper.chmod(0o755)
    import_marker = tmp_path / "ambient-uvicorn-imported"
    (tmp_path / "uvicorn.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        "Path(os.environ['LAUNCHER_TEST_IMPORT_MARKER']).touch()\n"
        "raise RuntimeError('ambient uvicorn module was imported')\n"
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    env = {
        **os.environ,
        "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
        "REAL_UV": real_uv,
        "UV_LAUNCHER_RECORD": str(record),
        "UV_PROJECT_ENVIRONMENT": str(tmp_path / "ambient-uv-environment"),
        "UV_OFFLINE": "1",
        "UV_PYTHON_DOWNLOADS": "never",
        "UVICORN_HOST": "0.0.0.0",
        "UVICORN_UDS": str(tmp_path / "ambient-uvicorn.sock"),
        "UVICORN_RELOAD": "1",
        "UVICORN_WORKERS": "4",
        "LAUNCHER_TEST_IMPORT_MARKER": str(import_marker),
        "PYTHONPATH": str(tmp_path),
        "WEB_CONCURRENCY": "8",
    }
    process = subprocess.Popen(
        [str(LAUNCHER), "--port", str(port)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        health = _wait_for_health(port, process)
        assert health["product_runtime"] == {"available": False, "status": "not_implemented"}
        opener = build_opener(ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/", timeout=3) as response:
            assert response.status == 200
            assert response.geturl().endswith("/ui/")
            assert b'<div id="app"' in response.read()
        with opener.open(f"http://127.0.0.1:{port}/ui/app.js", timeout=3) as response:
            assert response.status == 200
            assert b"Control Plane overview" in response.read()
        with opener.open(f"http://127.0.0.1:{port}/ui/styles.css", timeout=3) as response:
            assert response.status == 200
            assert response.headers.get_content_type() == "text/css"
        with opener.open(f"http://127.0.0.1:{port}/docs", timeout=3) as response:
            assert response.status == 200
            assert b"Swagger UI" in response.read()

        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=5) == -signal.SIGTERM
        output = process.stdout.read() if process.stdout else ""
        assert f"http://127.0.0.1:{port}/docs" in output
        assert f"http://127.0.0.1:{port}/ui/" in output
        assert f"http://127.0.0.1:{port}/api/v1/status" in output
        assert "Fixture API is not configured" in output
        assert "no execution is started" in output
        assert "Application shutdown complete" in output
        assert not import_marker.exists()
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    invocation = record.read_text().splitlines()
    assert f"ENV={ROOT / '.venv'}" in invocation
    assert "ARG=sync" in invocation
    assert "ARG=--locked" in invocation
    assert "ARG=--project" in invocation
    assert f"ARG={ROOT}" in invocation
    assert "ARG=--python" in invocation
    assert "ARG=3.13.12" in invocation


def _launcher_env(tmp_path: Path) -> dict[str, str]:
    real_uv = shutil.which("uv")
    assert real_uv is not None
    return {
        **os.environ,
        "UV_OFFLINE": "1",
        "UV_PYTHON_DOWNLOADS": "never",
        "UVICORN_HOST": "0.0.0.0",
        "WEB_CONCURRENCY": "8",
        "PYTHONPATH": str(tmp_path),
    }


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def test_launcher_serves_the_fixture_api_for_an_explicit_root(tmp_path: Path) -> None:
    port = _free_port()
    root = tmp_path / "fixture-root"
    process = subprocess.Popen(
        [str(LAUNCHER), "--port", str(port), "--fixture-root", str(root)],
        cwd=tmp_path,
        env=_launcher_env(tmp_path),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        health = _wait_for_health(port, process)
        assert health["product_runtime"] == {"available": False, "status": "not_implemented"}
        opener = build_opener(ProxyHandler({}))
        base = f"http://127.0.0.1:{port}/api/v1"
        with opener.open(f"{base}/status", timeout=5) as response:
            status = json.loads(response.read())
        assert status["fixture_runtime_configured"] is True
        assert status["enabled_scenarios"] == list(FIXTURE_SCENARIOS)
        assert status["runtime"]["state"] == "NOT_STARTED"
        assert root.is_dir() and (root.stat().st_mode & 0o777) == 0o700

        from urllib.request import Request

        write = Request(
            f"{base}/projects",
            data=b'{"name": "Launcher project"}',
            headers={"Content-Type": "application/json", "X-Agent-Harness": "1"},
            method="POST",
        )
        with opener.open(write, timeout=5) as response:
            assert response.status == 201
            project_id = json.loads(response.read())["project_id"]
        for scenario in FIXTURE_SCENARIOS:
            task_request = Request(
                f"{base}/projects/{project_id}/tasks",
                data=json.dumps(
                    {
                        "expected_revision": 1,
                        "goal": f"Exercise {scenario}",
                        "scenario": scenario,
                        "client_request_id": f"request.launcher.{scenario.lower()}",
                    }
                ).encode("ascii"),
                headers={"Content-Type": "application/json", "X-Agent-Harness": "1"},
                method="POST",
            )
            with opener.open(task_request, timeout=5) as response:
                assert response.status == 201
                submitted = json.loads(response.read())
            assert submitted["submission"]["scenario"] == scenario
        unprotected = Request(
            f"{base}/projects",
            data=b'{"name": "No header"}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            opener.open(unprotected, timeout=5)
        except Exception as error:
            assert getattr(error, "code", None) == 403
        else:
            raise AssertionError("a write without the custom header must be refused")
        foreign_host = Request(f"{base}/status", headers={"Host": "evil.example"})
        try:
            opener.open(foreign_host, timeout=5)
        except Exception as error:
            assert getattr(error, "code", None) == 403
        else:
            raise AssertionError("a foreign Host must be refused")

        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=5) == -signal.SIGTERM
        output = process.stdout.read() if process.stdout else ""
        assert "Fixture API enabled" in output
        assert "No execution starts until an explicit Runtime START" in output
        assert "Traceback" not in output
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def test_launcher_refuses_an_unsafe_existing_fixture_root_with_a_fixed_message(
    tmp_path: Path,
) -> None:
    root = tmp_path / "empty-root"
    root.mkdir(mode=0o700)
    result = subprocess.run(
        [str(LAUNCHER), "--port", str(_free_port()), "--fixture-root", str(root)],
        cwd=tmp_path,
        env=_launcher_env(tmp_path),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 2
    assert "Error: the fixture root is missing a required store or directory." in result.stderr
    assert "Traceback" not in result.stderr
    assert str(root) not in result.stderr
    assert list(root.iterdir()) == []
