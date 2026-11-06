"""Regression tests for the Tidal singleton session lifecycle."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import tidal_dl_ng.config as config
from tidal_dl_ng.config import Tidal
from tidal_dl_ng.model.cfg import Settings as ModelSettings


def test_logout_rebuilds_singleton_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Logging out must leave the singleton usable for the next login."""
    monkeypatch.setattr(config, "path_file_token", lambda: str(tmp_path / "token.json"))
    monkeypatch.setattr(Tidal, "path_base", str(tmp_path))
    Tidal._instances.pop(Tidal, None)

    try:
        settings = SimpleNamespace(data=ModelSettings())
        tidal = Tidal(settings)
        assert hasattr(tidal, "session")

        assert tidal.logout() is True

        assert hasattr(tidal, "session")
        assert tidal.token_from_storage is False
        assert tidal.data.access_token is None
        assert tidal.session.check_login() is False
        assert tidal.settings_apply() is True

        # A later reload returns the same singleton, now with a fresh session.
        reloaded = Tidal(settings)
        assert reloaded is tidal
        assert hasattr(reloaded, "session")
        assert reloaded.settings_apply() is True
    finally:
        Tidal._instances.pop(Tidal, None)
