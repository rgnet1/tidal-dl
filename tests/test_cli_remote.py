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
    with patch.object(remote.requests, "request", return_value=_response(200, body)) as post:
        result = runner.invoke(app, ["--url", "https://tidal.com/track/1", "--server", "nas:8001"])

    assert result.exit_code == 0, result.output
    assert 'Queued track "Song"' in result.output
    post.assert_called_once_with(
        "POST",
        "http://nas:8001/api/download/url",
        json={"url": "https://tidal.com/track/1"},
        timeout=remote.REQUESTS_TIMEOUT_SEC,
    )


def test_cli_url_lyrics_only_flag() -> None:
    body = {"media_type": "album", "media_id": "7", "title": "Album", "lyrics_only": True, "queue_size": 1}
    with patch.object(remote.requests, "request", return_value=_response(200, body)) as request:
        result = runner.invoke(app, ["--url", "https://tidal.com/album/7", "--lyrics-only", "--server", "nas:8001"])

    assert result.exit_code == 0, result.output
    assert 'Queued lyrics for album "Album"' in result.output
    assert request.call_args.kwargs["json"] == {"url": "https://tidal.com/album/7", "lyrics_only": True}


def test_cli_url_with_audio_overrides_server_setting() -> None:
    body = {"media_type": "track", "media_id": "1", "title": "Song", "lyrics_only": False, "queue_size": 1}
    with patch.object(remote.requests, "request", return_value=_response(200, body)) as request:
        runner.invoke(app, ["--url", "https://tidal.com/track/1", "--with-audio"])

    assert request.call_args.kwargs["json"] == {"url": "https://tidal.com/track/1", "lyrics_only": False}


def test_cli_url_reports_server_error() -> None:
    with patch.object(remote.requests, "request", return_value=_response(400, {"detail": "Not a TIDAL media URL"})):
        result = runner.invoke(app, ["--url", "https://example.com"])

    assert result.exit_code == 1
    assert "Not a TIDAL media URL" in result.output


def test_cli_url_reports_unreachable_server() -> None:
    with patch.object(remote.requests, "request", side_effect=requests.ConnectionError("refused")):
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
    with patch.object(remote.requests, "request", return_value=_response(200, body)) as post:
        result = runner.invoke(app, ["--url", "https://tidal.com/album/7"])

    assert result.exit_code == 0, result.output
    assert post.call_args.args == ("POST", "http://nas:8001/api/download/url")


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


SETTINGS = {"quality_audio": "HI_RES_LOSSLESS", "skip_existing": True, "downloads_concurrent_max": 3}


def test_remote_get_lists_all_settings() -> None:
    with patch.object(remote.requests, "request", return_value=_response(200, SETTINGS)) as request:
        result = runner.invoke(app, ["remote", "get", "--server", "nas:8001"])

    assert result.exit_code == 0, result.output
    assert "quality_audio = HI_RES_LOSSLESS" in result.output
    assert "skip_existing = true" in result.output
    assert request.call_args.args == ("GET", "http://nas:8001/api/settings")


def test_remote_get_one_value_prints_only_the_value() -> None:
    with patch.object(remote.requests, "request", return_value=_response(200, SETTINGS)):
        result = runner.invoke(app, ["remote", "get", "downloads_concurrent_max"])

    assert result.exit_code == 0, result.output
    assert result.output == "3\n"


def test_remote_get_unknown_key() -> None:
    with patch.object(remote.requests, "request", return_value=_response(200, SETTINGS)):
        result = runner.invoke(app, ["remote", "get", "nope"])

    assert result.exit_code == 1
    assert "unknown setting 'nope'" in result.output


def test_remote_set_sends_only_that_key() -> None:
    updated = {**SETTINGS, "skip_existing": False}
    with patch.object(remote.requests, "request", return_value=_response(200, updated)) as request:
        result = runner.invoke(app, ["remote", "set", "skip_existing", "false", "--server", "nas:8001"])

    assert result.exit_code == 0, result.output
    assert result.output == "skip_existing = false\n"
    request.assert_called_once_with(
        "PATCH",
        "http://nas:8001/api/settings",
        json={"skip_existing": "false"},
        timeout=remote.REQUESTS_TIMEOUT_SEC,
    )


def test_remote_set_reports_validation_error() -> None:
    detail = [{"loc": ["body", "bogus"], "msg": "Extra inputs are not permitted", "type": "extra_forbidden"}]
    with patch.object(remote.requests, "request", return_value=_response(422, {"detail": detail})):
        result = runner.invoke(app, ["remote", "set", "bogus", "1"])

    assert result.exit_code == 1
    assert "422: bogus: Extra inputs are not permitted" in result.output


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--server", "top:1", "remote", "set", "lyrics_only", "true"], "http://top:1/api/settings"),
        (["remote", "set", "lyrics_only", "true", "--server", "sub:2"], "http://sub:2/api/settings"),
        (
            ["--server", "top:1", "remote", "set", "lyrics_only", "true", "--server", "sub:2"],
            "http://sub:2/api/settings",
        ),
    ],
)
def test_remote_uses_top_level_or_own_server(args: list[str], expected: str) -> None:
    with patch.object(remote.requests, "request", return_value=_response(200, {"lyrics_only": True})) as request:
        result = runner.invoke(app, args)

    assert result.exit_code == 0, result.output
    assert request.call_args.args == ("PATCH", expected)
