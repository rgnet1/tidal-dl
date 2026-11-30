"""Tests for scripts/publish_release.py, the GitHub/Forgejo release uploader used by CI."""

import importlib.util
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar

import pytest

PATH_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "publish_release.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("publish_release", PATH_SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


publish_release = _load_script()

CHANGELOG = """# v2.3.0

New CLI.

- `tidal-dl-ng --url`

# v2.2.1

Old.
"""


def test_changelog_section_extracts_tag() -> None:
    assert publish_release.changelog_section(CHANGELOG, "v2.3.0") == "New CLI.\n\n- `tidal-dl-ng --url`"
    assert publish_release.changelog_section(CHANGELOG, "v2.2.1") == "Old."


def test_changelog_section_missing_tag() -> None:
    assert publish_release.changelog_section(CHANGELOG, "v9.9.9") == "Release v9.9.9."


def test_forge_for_github_and_forgejo() -> None:
    github = publish_release.forge_for("https://github.com", "o/r")
    assert github.is_github
    assert github.api == "https://api.github.com/repos/o/r"
    assert github.uploads == "https://uploads.github.com/repos/o/r"

    forgejo = publish_release.forge_for("https://git.example.com/", "o/r")
    assert not forgejo.is_github
    assert forgejo.api == forgejo.uploads == "https://git.example.com/api/v1/repos/o/r"
    assert forgejo.auth_scheme == "token"


class _FakeForge(BaseHTTPRequestHandler):
    """Minimal release API: 404 for a missing tag, create, and asset upload."""

    calls: ClassVar[list[dict[str, Any]]] = []

    def _reply(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        self.calls.append({"method": "GET", "path": self.path})
        self._reply(404, {"message": "not found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        self.calls.append(
            {
                "method": "POST",
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "type": self.headers.get("Content-Type"),
                "body": body,
            }
        )
        if self.path.endswith("/releases"):
            self._reply(201, {"id": 7, "assets": []})
        else:
            self._reply(201, {"name": "asset"})

    def log_message(self, *args: Any) -> None:
        return


@pytest.fixture
def fake_forge() -> Iterator[str]:
    _FakeForge.calls = []
    server = HTTPServer(("127.0.0.1", 0), _FakeForge)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_main_publishes_to_forgejo(fake_forge: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "tidal_dl_ng-2.3.0-py3-none-any.whl").write_bytes(b"wheel-bytes")
    (tmp_path / "CHANGELOG.md").write_text(CHANGELOG)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RELEASE_TOKEN", "secret")
    monkeypatch.setenv("GITHUB_SERVER_URL", fake_forge)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")

    assert publish_release.main(["v2.3.0", str(dist)]) == 0

    get, create, upload = _FakeForge.calls
    assert get["path"] == "/api/v1/repos/o/r/releases/tags/v2.3.0"
    assert create["path"] == "/api/v1/repos/o/r/releases"
    assert create["auth"] == "token secret"
    assert json.loads(create["body"]) == {
        "tag_name": "v2.3.0",
        "name": "v2.3.0",
        "body": "New CLI.\n\n- `tidal-dl-ng --url`",
    }
    assert upload["path"] == "/api/v1/repos/o/r/releases/7/assets?name=tidal_dl_ng-2.3.0-py3-none-any.whl"
    assert upload["type"].startswith("multipart/form-data; boundary=")
    assert b'name="attachment"; filename="tidal_dl_ng-2.3.0-py3-none-any.whl"' in upload["body"]
    assert b"wheel-bytes" in upload["body"]


def test_main_requires_token(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("RELEASE_TOKEN", raising=False)
    assert publish_release.main(["v2.3.0", str(tmp_path)]) == 2
