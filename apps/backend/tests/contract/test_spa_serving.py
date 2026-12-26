"""Tests for serving the built frontend SPA statically from FastAPI."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from apps.backend.core.config import AppSettings
from apps.backend.core.errors import SECURITY_HEADERS
from apps.backend.core.logging import close_logging_handlers
from apps.backend.main import create_app


def _make_app(tmp_path: Path, dist_dir: Path):
    settings = AppSettings(
        host="127.0.0.1",
        port=8000,
        launch_token="launch-tok-s5",
        shutdown_token="shutdown-tok-s5",
        worker_token="worker-tok-s5",
        db_path=tmp_path / "parking.db",
        frontend_dist_dir=dist_dir,
        worker_spawn_enabled=False,
    )
    return create_app(settings=settings)


def _assert_security_headers(headers) -> None:
    for header_name, expected in SECURITY_HEADERS.items():
        assert headers.get(header_name) == expected
    assert headers.get("X-Request-Id")


def test_spa_routes_and_assets_served_with_security_headers(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text(
        '<!doctype html><html><body><div id="root">SPA_OK</div></body></html>',
        encoding="utf-8",
    )
    (dist_dir / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('smart-parking');", encoding="utf-8")

    app = _make_app(tmp_path, dist_dir)
    try:
        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            for route in ("/", "/zones", "/violations", "/health"):
                res = client.get(route)
                assert res.status_code == 200
                assert "text/html" in res.headers["content-type"]
                assert "SPA_OK" in res.text
                assert res.headers.get("cache-control") == "no-cache"
                _assert_security_headers(res.headers)

            asset = client.get("/assets/app.js")
            assert asset.status_code == 200
            assert "smart-parking" in asset.text
            assert asset.headers.get("cache-control") == "public, max-age=31536000, immutable"
            _assert_security_headers(asset.headers)

            favicon = client.get("/favicon.svg")
            assert favicon.status_code == 200
            assert favicon.headers.get("cache-control") == "public, max-age=86400"
            _assert_security_headers(favicon.headers)
    finally:
        close_logging_handlers(app.state.logger)


def test_api_and_internal_404_remain_json_error_response(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text(
        "<!doctype html><html><body>SPA_OK</body></html>",
        encoding="utf-8",
    )

    app = _make_app(tmp_path, dist_dir)
    try:
        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            api_404 = client.get("/api/v1/nonexistent")
            assert api_404.status_code == 404
            body = api_404.json()
            assert body["error_code"] == "NOT_FOUND"
            assert isinstance(body["message"], str)
            assert isinstance(body["details"], list)
            assert isinstance(body["request_id"], str)
            _assert_security_headers(api_404.headers)

            internal_404 = client.get("/__internal/nonexistent")
            assert internal_404.status_code == 404
            assert internal_404.json()["error_code"] == "NOT_FOUND"
            _assert_security_headers(internal_404.headers)
    finally:
        close_logging_handlers(app.state.logger)


def test_static_asset_rejects_path_traversal(tmp_path: Path) -> None:
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("TOP_SECRET", encoding="utf-8")

    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html>SPA</html>", encoding="utf-8")

    app = _make_app(tmp_path, dist_dir)
    try:
        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            for traversal_path in (
                "/assets/../../secret.txt",
                "/assets/%2e%2e/%2e%2e/secret.txt",
            ):
                res = client.get(traversal_path)
                assert res.status_code == 404
                assert "TOP_SECRET" not in res.text
                _assert_security_headers(res.headers)
    finally:
        close_logging_handlers(app.state.logger)


def test_placeholder_returned_when_dist_missing(tmp_path: Path) -> None:
    missing_dist = tmp_path / "does-not-exist"
    app = _make_app(tmp_path, missing_dist)
    try:
        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            res = client.get("/")
            assert res.status_code == 200
            assert "Walking Skeleton Ready" in res.text
            assert res.headers.get("cache-control") == "no-cache"
            _assert_security_headers(res.headers)
    finally:
        close_logging_handlers(app.state.logger)
