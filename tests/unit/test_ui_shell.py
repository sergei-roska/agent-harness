from fastapi.testclient import TestClient

from agent_harness.control_plane.app import app


def test_ui_routes_serve_package_shell_and_assets() -> None:
    with TestClient(app) as client:
        root = client.get("/", follow_redirects=False)
        ui = client.get("/ui/")
        stylesheet = client.get("/ui/styles.css")
        script = client.get("/ui/app.js")
        health = client.get("/health")
        docs = client.get("/docs")

    assert root.status_code == 307
    assert root.headers["location"] == "/ui/"
    assert ui.status_code == 200
    assert ui.headers["content-type"].startswith("text/html")
    assert b"Control Plane overview" in ui.content
    assert b"/ui/styles.css" in ui.content
    assert b"/ui/app.js" in ui.content
    theme_bootstrap = ui.text.index("localStorage.getItem('harness-ui-theme')")
    stylesheet_link = ui.text.index('<link rel="stylesheet" href="/ui/styles.css">')
    assert theme_bootstrap < stylesheet_link
    assert stylesheet.status_code == 200
    assert stylesheet.headers["content-type"].startswith("text/css")
    assert b"--canvas:" in stylesheet.content
    assert script.status_code == 200
    assert script.headers["content-type"].startswith("text/javascript")
    assert b"fetch('/health'" in script.content
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert docs.status_code == 200


def test_ui_shell_does_not_claim_fixture_product_records_or_runtime_state() -> None:
    with TestClient(app) as client:
        html = client.get("/ui/").text
        script = client.get("/ui/app.js").text

    for unsupported_claim in ("TASK-104", "Good morning, Alex", "Project pulse", "Start Runtime"):
        assert unsupported_claim not in html
    assert "Task records are unavailable" in html
    assert "Project selection is not connected yet" in html
    assert "process liveness only" in script
    assert "Runtime status remains unknown" in script
    assert "localStorage.setItem('harness-ui-instruction-draft'" in script
    assert "fetch('/health'" in script
    assert "fetch('http" not in script


def test_ui_routes_do_not_expose_arbitrary_files() -> None:
    with TestClient(app) as client:
        traversal = client.get("/ui/%2e%2e/%2e%2e/README.md")
        arbitrary = client.get("/ui/web/index.html")

    assert traversal.status_code == 404
    assert arbitrary.status_code == 404
