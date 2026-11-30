"""Tests for ``tidal-dl-ng --url`` and ``tidal-dl-ng setup``, which talk to a Tidal DL Pro server."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from typer.testing import CliRunner

from tidal_dl_ng import remote
from tidal_dl_ng.cli import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the client config at a temp dir and clear the server env var."""
    monkeypatch.setenv(remote.ENV_CONFIG_DIR, str(tmp_path))
    monkeypatch.delenv(remote.ENV_SERVER, raising=False)
    return tmp_path / "config.json"


def _response(status: int, body: dict[str, Any]) -> MagicMock:
    """Build a fake ``requests`` response usable as a context manager."""
    response = MagicMock()
    response.ok = status < 400
    response.status_code = status
    response.json.return_value = body
    response.text = str(body)
    response.__enter__.return_value = response
    return response


@pytest.mark.parametrize(
    ("given", "env", "expected"),
    [
        (None, None, "http://localhost:8001"),
        (None, "192.168.1.5:8001", "http://192.168.1.5:8001"),
        ("https://nas.local:9000/", "ignored:1", "https://nas.local:9000"),
    ],
)
def test_server_base_url(monkeypatch: pytest.MonkeyPatch, given: str | None, env: str | None, expected: str) -> None:
    if env is not None:
        monkeypatch.setenv(remote.ENV_SERVER, env)
    assert remote.server_base_url(given) == expected


def test_cli_url_posts_to_server() -> None:
    body = {"media_type": "track", "media_id": "1", "title": "Song", "queue_size": 1}
    with patch.object(remote.requests, "post", return_value=_response(200, body)) as post:
        result = runner.invoke(app, ["--url", "https://tidal.com/track/1", "--server", "nas:8001"])

    assert result.exit_code == 0, result.output
    assert 'Queued track "Song"' in result.output
    post.assert_called_once_with(
        "http://nas:8001/api/download/url",
        json={"url": "https://tidal.com/track/1"},
        timeout=remote.REQUESTS_TIMEOUT_SEC,
    )


def test_cli_url_reports_server_error() -> None:
    with patch.object(remote.requests, "post", return_value=_response(400, {"detail": "Not a TIDAL media URL"})):
        result = runner.invoke(app, ["--url", "https://example.com"])

    assert result.exit_code == 1
    assert "Not a TIDAL media URL" in result.output


def test_cli_url_reports_unreachable_server() -> None:
    with patch.object(remote.requests, "post", side_effect=requests.ConnectionError("refused")):
        result = runner.invoke(app, ["-u", "https://tidal.com/track/1"])

    assert result.exit_code == 1
    assert "Could not reach" in result.output


def test_server_base_url_prefers_env_over_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    remote.save_server("saved:1")
    assert remote.server_base_url(None) == "http://saved:1"
    monkeypatch.setenv(remote.ENV_SERVER, "env:2")
    assert remote.server_base_url(None) == "http://env:2"


def test_load_saved_server_ignores_bad_file(isolated_config: Path) -> None:
    isolated_config.write_text("not json")
    assert remote.load_saved_server() is None


def test_setup_saves_and_checks_server(isolated_config: Path) -> None:
    status = {"authenticated": True, "queued": 0, "engine": "tidal-dl-ng"}
    with patch.object(remote.requests, "get", return_value=_response(200, status)) as get:
        result = runner.invoke(app, ["setup", "192.168.1.10:8001/"])

    assert result.exit_code == 0, result.output
    assert "logged in to TIDAL" in result.output
    assert json.loads(isolated_config.read_text()) == {"server": "http://192.168.1.10:8001"}
    get.assert_called_once_with("http://192.168.1.10:8001/api/status", timeout=remote.STATUS_TIMEOUT_SEC)


def test_setup_then_url_uses_saved_server() -> None:
    runner.invoke(app, ["setup", "nas:8001", "--no-check"])
    body = {"media_type": "album", "media_id": "7", "title": "Album", "queue_size": 1}
    with patch.object(remote.requests, "post", return_value=_response(200, body)) as post:
        result = runner.invoke(app, ["--url", "https://tidal.com/album/7"])

    assert result.exit_code == 0, result.output
    assert post.call_args.args[0] == "http://nas:8001/api/download/url"


def test_setup_prompts_when_no_argument(isolated_config: Path) -> None:
    result = runner.invoke(app, ["setup", "--no-check"], input="10.0.0.5:8001\n")

    assert result.exit_code == 0, result.output
    assert json.loads(isolated_config.read_text())["server"] == "http://10.0.0.5:8001"


def test_setup_unreachable_server_still_saves(isolated_config: Path) -> None:
    with patch.object(remote.requests, "get", side_effect=requests.ConnectionError("refused")):
        result = runner.invoke(app, ["setup", "nas:9"])

    assert result.exit_code == 1
    assert "Could not reach" in result.output
    assert json.loads(isolated_config.read_text())["server"] == "http://nas:9"
