"""Tests for gateway /p/ public mobile web page hosting and security guards."""

from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient

from app.config import ConfigManager
from app.database import Database
from app.notifiers.manager import NotificationManager
from app.qq_bridge import QQClientManager
from app.server import create_gateway_app
from app.task_manager import TaskManager
from app.tunnel import TunnelManager


def _build_gateway_client(tmp_path: Path) -> tuple[TestClient, Path]:
    workdir = tmp_path / "workspace"
    public_dir = workdir / "public_pages"
    public_dir.mkdir(parents=True, exist_ok=True)

    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg_mgr.update(
        {
            "server": {"api_token": "tok_secret_123", "auth_enabled": True},
            "routing": {"default_workdir": str(workdir)},
            "notifiers": {"windows_toast": {"enabled": False}},
        }
    )
    db = Database(tmp_path / "hub.db")
    qq = QQClientManager(cfg_mgr)
    tunnel = TunnelManager()
    notifier_mgr = NotificationManager(cfg_mgr, qq_manager=qq)
    tm = TaskManager(cfg_mgr, db, notifier_mgr)
    app = create_gateway_app(cfg_mgr, tm, tunnel)
    return TestClient(app), public_dir


def test_public_pages_root_without_index_returns_404_hint(tmp_path: Path) -> None:
    client, _ = _build_gateway_client(tmp_path)

    r1 = client.get("/p")
    assert r1.status_code == 404
    assert "请使用完整的分享链接访问对应网页" in r1.text

    r2 = client.get("/p/")
    assert r2.status_code == 404
    assert "请使用完整的分享链接访问对应网页" in r2.text


def test_public_pages_root_with_index_serves_html(tmp_path: Path) -> None:
    client, public_dir = _build_gateway_client(tmp_path)
    (public_dir / "index.html").write_text("<html><body>占位页</body></html>", encoding="utf-8")

    for path in ("/p", "/p/"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert "text/html" in resp.headers.get("content-type", "")
        assert "占位页" in resp.text


def test_public_pages_serves_slug_redirect_html_and_assets(tmp_path: Path) -> None:
    client, public_dir = _build_gateway_client(tmp_path)
    demo = public_dir / "demo"
    demo.mkdir(parents=True, exist_ok=True)
    (demo / "index.html").write_text("<html><body><h1>你好手机</h1></body></html>", encoding="utf-8")
    (demo / "app.js").write_text("console.log('ok');", encoding="utf-8")

    # Directory without trailing slash redirects to trailing slash
    r_redir = client.get("/p/demo", follow_redirects=False)
    assert r_redir.status_code == 307
    assert r_redir.headers["location"] == "/p/demo/"

    r_page = client.get("/p/demo/")
    assert r_page.status_code == 200
    assert "text/html" in r_page.headers.get("content-type", "")
    assert "你好手机" in r_page.text

    r_js = client.get("/p/demo/app.js")
    assert r_js.status_code == 200
    assert "console.log('ok');" in r_js.text

    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["ok"] is True


def test_public_pages_blocks_traversal_hidden_and_sensitive_files(tmp_path: Path) -> None:
    client, public_dir = _build_gateway_client(tmp_path)
    (tmp_path / "config.json").write_text('{"secret":"leak"}', encoding="utf-8")
    (public_dir / ".env").write_text("SECRET=1", encoding="utf-8")

    demo = public_dir / "demo"
    demo.mkdir(parents=True, exist_ok=True)
    (demo / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    (demo / ".secret").write_text("hidden", encoding="utf-8")
    (demo / "server.ps1").write_text("Write-Output 'nope'", encoding="utf-8")

    assert client.get("/p/../config.json").status_code == 404
    assert client.get("/p/%2e%2e/config.json").status_code == 404
    assert client.get("/p/.env").status_code == 404
    assert client.get("/p/demo/.secret").status_code == 404
    assert client.get("/p/demo/server.ps1").status_code == 404
    assert client.get("/p/does-not-exist/").status_code == 404
