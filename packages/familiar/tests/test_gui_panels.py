import asyncio
import json
from contextlib import asynccontextmanager
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from familiar import plugins
from familiar.config import AppConfig
from familiar.gui import server
from familiar.interfaces import PanelError

TOKEN = {"X-Familiar-Token": "test-token"}


class FakePanel:
    name = "fake"
    title = "Fake panel"
    api_version = "2.7"

    def __init__(self, config):
        self.config = config
        self.directory = None
        self.closed = False
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    def static_dir(self):
        return self.directory

    async def handle(self, action, payload):
        match action:
            case "echo":
                return payload
            case "bad_input":
                raise PanelError("Invalid value", 422)
            case "crash":
                raise ValueError("private feed URL")
            case "wait":
                self.entered.set()
                await self.release.wait()
                return {}
            case _:
                raise PanelError("Unknown panel action", 404)

    async def close(self):
        self.closed = True


async def request(app, method, path, *, headers=None, payload=None):
    transport = Mock()
    transport.get_extra_info.return_value = ("127.0.0.1", 8765)
    mocked = make_mocked_request(method, path, headers, transport=transport, app=app)
    if payload is not None:
        mocked._read_bytes = json.dumps(payload).encode()
    return await app._handle(mocked)


@asynccontextmanager
async def running(app):
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        yield partial(request, app)
    finally:
        await runner.cleanup()


@pytest.fixture
def panel_app(monkeypatch, tmp_path):
    config = AppConfig()
    panel = FakePanel(config)
    panel.directory = tmp_path / "static"
    panel.directory.mkdir()
    (panel.directory / "panel.js").write_text("export function mount() {}", encoding="utf-8")

    def load(received_config):
        assert received_config is config
        return [panel]

    monkeypatch.setattr(server, "gui_panels", load)
    return panel, server.create_app(config, token="test-token")


async def test_list_dispatch_and_close(panel_app):
    panel, app = panel_app
    async with running(app) as send:
        response = await send("GET", "/api/panels", headers=TOKEN)
        assert response.status == 200
        assert json.loads(response.text) == {"panels": [{"name": "fake", "title": "Fake panel"}]}
        response = await send("POST", "/api/panels/fake/echo", headers=TOKEN, payload={"value": 1})
        assert response.status == 200
        assert json.loads(response.text) == {"value": 1}
    assert panel.closed


async def test_panels_require_token_and_check_origin(panel_app):
    _, app = panel_app
    async with running(app) as send:
        assert (await send("GET", "/api/panels")).status == 403
        assert (await send("POST", "/api/panels/fake/echo", payload={})).status == 403
        response = await send(
            "POST",
            "/api/panels/fake/echo",
            headers={**TOKEN, "Origin": "http://example.org"},
            payload={},
        )
        assert response.status == 403


@pytest.mark.parametrize("path", ["absent/echo", "fake/unknown", "fake/Echo", "fake/echo-more"])
async def test_unknown_panel_or_action(panel_app, path):
    _, app = panel_app
    async with running(app) as send:
        response = await send("POST", f"/api/panels/{path}", headers=TOKEN, payload={})
        assert response.status == 404


async def test_invalid_body_and_panel_error(panel_app):
    _, app = panel_app
    async with running(app) as send:
        response = await send("POST", "/api/panels/fake/echo", headers=TOKEN, payload=[])
        assert response.status == 400
        assert json.loads(response.text) == {"error": "Request body must be an object"}
        response = await send("POST", "/api/panels/fake/bad_input", headers=TOKEN, payload={})
        assert response.status == 422
        assert json.loads(response.text) == {"error": "Invalid value"}


async def test_unexpected_error_hides_details(panel_app, caplog):
    _, app = panel_app
    async with running(app) as send:
        response = await send(
            "POST", "/api/panels/fake/crash", headers=TOKEN, payload={"url": "private request body"}
        )
        assert response.status == 500
        assert json.loads(response.text) == {"error": "Panel action failed"}
    assert "GUI panel fake action crash failed (ValueError)" in caplog.text
    assert "private feed URL" not in caplog.text
    assert "private request body" not in caplog.text


async def test_static_files_and_symlinks(panel_app, tmp_path):
    panel, app = panel_app
    outside = tmp_path / "secret"
    outside.write_text("secret", encoding="utf-8")
    (panel.directory / "outside").symlink_to(outside)
    (panel.directory / "inside").symlink_to(panel.directory / "panel.js")
    async with running(app) as send:
        response = await send("GET", "/panels/fake/panel.js")
        assert response.status == 200
        assert response._path.read_text(encoding="utf-8") == "export function mount() {}"
        assert (await send("GET", "/panels/fake/outside")).status == 404
        assert (await send("GET", "/panels/fake/inside")).status == 404


async def test_actions_serialize(panel_app):
    panel, app = panel_app
    async with running(app) as send:
        first = asyncio.create_task(
            send("POST", "/api/panels/fake/wait", headers=TOKEN, payload={})
        )
        await asyncio.wait_for(panel.entered.wait(), 2)
        second = asyncio.create_task(
            send("POST", "/api/panels/fake/echo", headers=TOKEN, payload={})
        )
        try:
            done, _ = await asyncio.wait([second], timeout=0.05)
            assert not done
        finally:
            panel.release.set()
        responses = await asyncio.wait_for(asyncio.gather(first, second), 2)
        assert [response.status for response in responses] == [200, 200]


async def test_action_timeout_releases_lock(panel_app, monkeypatch):
    _, app = panel_app
    monkeypatch.setattr(server, "PANEL_TIMEOUT", 0.05)
    async with running(app) as send:
        response = await send("POST", "/api/panels/fake/wait", headers=TOKEN, payload={})
        assert response.status == 500
        assert json.loads(response.text) == {"error": "Panel action failed"}
        assert (
            await send("POST", "/api/panels/fake/echo", headers=TOKEN, payload={})
        ).status == 200


def test_loader_skips_invalid_names_and_broken_plugins(monkeypatch, caplog):
    def broken():
        raise RuntimeError("private load failure")

    def entry(name, load=None):
        return SimpleNamespace(name=name, load=load or (lambda: FakePanel))

    class ValidPanel(FakePanel):
        name = "good_1-panel"

    class IncompatiblePanel(FakePanel):
        name = "incompatible"
        api_version = "1.0"

    entries = [
        entry("play"),
        entry("personas"),
        entry("Bad"),
        entry("../bad"),
        entry("a" * 41),
        entry("mismatch"),
        entry(IncompatiblePanel.name, lambda: IncompatiblePanel),
        entry("broken", broken),
        entry(ValidPanel.name, lambda: ValidPanel),
    ]

    def entry_points(*, group):
        assert group == "familiar.gui_panels"
        return entries

    monkeypatch.setattr(plugins, "entry_points", entry_points)
    config = AppConfig()
    (panel,) = plugins.gui_panels(config)
    assert panel.name == ValidPanel.name
    assert panel.config is config
    for invalid in entries[:-1]:
        assert f"Skipping GUI panel {invalid.name!r}" in caplog.text
    assert "private load failure" not in caplog.text


async def test_launcher_files_are_revalidated_on_every_load():
    """Updates must show without a hard reload: static files say Cache-Control: no-cache."""
    from aiohttp.test_utils import TestClient, TestServer

    app = server.create_app(AppConfig(), token="t")
    async with TestClient(TestServer(app, shutdown_timeout=0.01)) as client:
        for path in ("/", "/app.js", "/style.css"):
            response = await client.get(path)
            assert response.headers.get("Cache-Control") == "no-cache", path
        api = await client.get("/api/panels", headers={"X-Familiar-Token": "t"})
        assert "no-cache" not in api.headers.get("Cache-Control", "")
