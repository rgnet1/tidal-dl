"""Tests for ``tidal-dl-ng update``, which reinstalls the CLI from a GitHub release wheel."""

import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from tidal_dl_ng import self_update
from tidal_dl_ng.cli import app

runner = CliRunner()
WHEEL_URL = "https://github.com/o/r/releases/download/v9.0.0/tidal_dl_ng-9.0.0-py3-none-any.whl"


def _release_response(tag: str = "v9.0.0", assets: list[dict[str, str]] | None = None) -> MagicMock:
    """Build a fake GitHub release response usable as a context manager."""
    if assets is None:
        assets = [
            {"name": "tidal_dl_ng-9.0.0.tar.gz", "browser_download_url": "https://x/sdist"},
            {"name": "tidal_dl_ng-9.0.0-py3-none-any.whl", "browser_download_url": WHEEL_URL},
        ]
    body: dict[str, Any] = {"tag_name": tag, "html_url": f"https://github.com/o/r/releases/{tag}", "assets": assets}
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = body
    response.__enter__.return_value = response
    return response


@pytest.mark.parametrize(
    ("text", "expected"),
    [("v2.3.0", (2, 3, 0)), ("2.10.1", (2, 10, 1)), ("v3", (3,)), ("2.4.0rc1", (2, 4, 0)), ("latest", ())],
)
def test_parse_version(text: str, expected: tuple[int, ...]) -> None:
    assert self_update.parse_version(text) == expected


def test_fetch_release_picks_wheel(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(self_update.ENV_UPDATE_REPO, "o/r")
    with patch.object(self_update.requests, "get", return_value=_release_response()) as get:
        release = self_update.fetch_release()

    assert get.call_args.args[0] == "https://api.github.com/repos/o/r/releases/latest"
    assert release.version == (9, 0, 0)
    assert release.wheel_url == WHEEL_URL


def test_fetch_release_by_tag_adds_v_prefix() -> None:
    with patch.object(self_update.requests, "get", return_value=_release_response("v2.3.0")) as get:
        self_update.fetch_release("2.3.0", repository="o/r")

    assert get.call_args.args[0] == "https://api.github.com/repos/o/r/releases/tags/v2.3.0"


def test_fetch_release_without_wheel() -> None:
    with (
        patch.object(self_update.requests, "get", return_value=_release_response(assets=[])),
        pytest.raises(self_update.UpdateError, match="no wheel"),
    ):
        self_update.fetch_release(repository="o/r")


def test_install_command_uv_tool(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "uv-receipt.toml").write_text("[tool]\n")
    monkeypatch.setattr(self_update.sys, "prefix", str(tmp_path))
    monkeypatch.setattr(self_update.shutil, "which", lambda _name: "/usr/bin/uv")

    command = self_update.install_command(WHEEL_URL)

    assert command[:4] == ["/usr/bin/uv", "tool", "install", "--force"]
    assert command[-1] == WHEEL_URL


def test_install_command_pip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(self_update.sys, "prefix", str(tmp_path))
    monkeypatch.setattr(self_update.importlib.util, "find_spec", lambda _name: object())

    command = self_update.install_command(WHEEL_URL, reinstall=True)

    assert command[:4] == [sys.executable, "-m", "pip", "install"]
    assert "--force-reinstall" in command
    assert command[-1] == WHEEL_URL


def test_install_command_uv_pip_without_pip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(self_update.sys, "prefix", str(tmp_path))
    monkeypatch.setattr(self_update.importlib.util, "find_spec", lambda _name: None)
    monkeypatch.setattr(self_update.shutil, "which", lambda _name: "/usr/bin/uv")

    assert self_update.install_command(WHEEL_URL)[:5] == ["/usr/bin/uv", "pip", "install", "--python", sys.executable]


def test_install_command_without_installer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(self_update.sys, "prefix", str(tmp_path))
    monkeypatch.setattr(self_update.importlib.util, "find_spec", lambda _name: None)
    monkeypatch.setattr(self_update.shutil, "which", lambda _name: None)

    with pytest.raises(self_update.UpdateError, match="Neither pip nor uv"):
        self_update.install_command(WHEEL_URL)


@pytest.fixture
def cli_update(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Run ``update`` as an installed 2.3.0 CLI, with installs recorded instead of run."""
    monkeypatch.setattr(self_update, "installed_version", lambda: (2, 3, 0))
    monkeypatch.setattr(self_update, "is_source_checkout", lambda: False)
    install = MagicMock(return_value=["pip"])
    monkeypatch.setattr(self_update, "install", install)
    import tidal_dl_ng.cli as cli

    for name in ("installed_version", "is_source_checkout", "install"):
        monkeypatch.setattr(cli, name, getattr(self_update, name))
    return install


def test_update_installs_newer_release(cli_update: MagicMock) -> None:
    with patch.object(self_update.requests, "get", return_value=_release_response()):
        result = runner.invoke(app, ["update"])

    assert result.exit_code == 0, result.output
    assert "Updated to v9.0.0." in result.output
    cli_update.assert_called_once_with(WHEEL_URL, reinstall=False)


def test_update_check_only_reports(cli_update: MagicMock) -> None:
    with patch.object(self_update.requests, "get", return_value=_release_response()):
        result = runner.invoke(app, ["update", "--check"])

    assert result.exit_code == 0, result.output
    assert "An update is available" in result.output
    cli_update.assert_not_called()


def test_update_skips_when_up_to_date(cli_update: MagicMock) -> None:
    with patch.object(self_update.requests, "get", return_value=_release_response("v2.3.0")):
        result = runner.invoke(app, ["update"])

    assert result.exit_code == 0, result.output
    assert "Up to date." in result.output
    cli_update.assert_not_called()


def test_update_refuses_source_checkout(cli_update: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    import tidal_dl_ng.cli as cli

    monkeypatch.setattr(cli, "is_source_checkout", lambda: True)
    with patch.object(self_update.requests, "get", return_value=_release_response()):
        result = runner.invoke(app, ["update"])

    assert result.exit_code == 1
    assert "git pull" in result.output
    cli_update.assert_not_called()
