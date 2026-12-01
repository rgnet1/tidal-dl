"""Send a TIDAL URL to a running Tidal DL Pro web server for download.

The server downloads with its own TIDAL login and saved settings, exactly as if
the link had been queued from the web UI. There is no authentication: the
server is meant to be reached on a trusted home network.

The server address is saved by ``tidal-dl-ng setup`` in ``~/.tidal-dl-ng/config.json``.
"""

import contextlib
import json
import os
from pathlib import Path

import requests

ENV_SERVER: str = "TIDAL_DL_SERVER"
ENV_CONFIG_DIR: str = "TIDAL_DL_NG_HOME"
DEFAULT_SERVER: str = "http://localhost:8001"
# (connect, read): fail fast on a wrong address, but give the server time to resolve an album.
REQUESTS_TIMEOUT_SEC: tuple[int, int] = (5, 60)
STATUS_TIMEOUT_SEC: int = 5


class RemoteDownloadError(Exception):
    """The server could not be reached or refused the URL."""


def path_config_file() -> Path:
    """Return the client config file path.

    Returns:
        Path: ``$TIDAL_DL_NG_HOME/config.json``, else ``~/.tidal-dl-ng/config.json``.
    """
    base = os.environ.get(ENV_CONFIG_DIR) or "~/.tidal-dl-ng"

    return Path(base).expanduser() / "config.json"


def normalize_server(server: str) -> str:
    """Add ``http://`` when no scheme is given and drop any trailing slash.

    Args:
        server (str): Server address such as ``192.168.1.10:8001``.

    Returns:
        str: Normalized base URL.
    """
    base = server.strip()
    if "://" not in base:
        base = "http://" + base

    return base.rstrip("/")


def load_saved_server() -> str | None:
    """Return the server saved by ``tidal-dl-ng setup``.

    Returns:
        str | None: The saved server, or None when nothing is saved or the file is unreadable.
    """
    path = path_config_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

    server = data.get("server") if isinstance(data, dict) else None

    return server if isinstance(server, str) and server.strip() else None


def save_server(server: str) -> Path:
    """Save the server address, keeping any other keys in the config file.

    Args:
        server (str): Server address; normalized before saving.

    Returns:
        Path: The config file written.
    """
    path = path_config_file()
    data: dict[str, object] = {}
    with contextlib.suppress(OSError, ValueError):
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded

    data["server"] = normalize_server(server)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    return path


def server_base_url(server: str | None) -> str:
    """Return the server base URL to use.

    Args:
        server (str | None): Value given on the command line, if any.

    Returns:
        str: ``server``, else ``$TIDAL_DL_SERVER``, else the saved server, else ``http://localhost:8001``,
            normalized by ``normalize_server``.
    """
    return normalize_server(server or os.environ.get(ENV_SERVER) or load_saved_server() or DEFAULT_SERVER)


def check_server(server: str) -> dict[str, object]:
    """Fetch ``/api/status`` from the server.

    Args:
        server (str): Server base URL.

    Returns:
        dict[str, object]: Status reply, including ``authenticated`` and ``engine``.

    Raises:
        RemoteDownloadError: When the server is unreachable or does not answer like Tidal DL Pro.
    """
    endpoint = f"{normalize_server(server)}/api/status"

    try:
        with requests.get(endpoint, timeout=STATUS_TIMEOUT_SEC) as response:
            response.raise_for_status()
            data = response.json()
    except (requests.RequestException, ValueError) as e:
        raise RemoteDownloadError(f"Could not reach {endpoint}: {e}") from e

    if not isinstance(data, dict) or "authenticated" not in data:
        raise RemoteDownloadError(f"{endpoint} did not answer like a Tidal DL Pro server")

    return data


def _call_server(method: str, path: str, server: str | None, payload: dict[str, object] | None = None) -> dict:
    """Send one JSON request to the server.

    Args:
        method (str): HTTP method.
        path (str): API path such as ``/api/settings``.
        server (str | None): Server base URL, or None (see ``server_base_url``).
        payload (dict[str, object] | None, optional): JSON body. Defaults to None.

    Returns:
        dict: Decoded JSON reply.

    Raises:
        RemoteDownloadError: When the server is unreachable or answers with an error.
    """
    endpoint = f"{server_base_url(server)}{path}"

    try:
        with requests.request(method, endpoint, json=payload, timeout=REQUESTS_TIMEOUT_SEC) as response:
            if response.ok:
                return response.json()

            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text

            raise RemoteDownloadError(f"Server returned {response.status_code}: {_format_detail(detail)}")
    except requests.RequestException as e:
        raise RemoteDownloadError(f"Could not reach {endpoint}: {e}") from e


def _format_detail(detail: object) -> str:
    """Turn a FastAPI error ``detail`` into one readable line.

    Args:
        detail (object): A message, or FastAPI's list of validation errors.

    Returns:
        str: The message.
    """
    if isinstance(detail, list):
        parts = []
        for error in detail:
            if isinstance(error, dict):
                field = ".".join(str(loc) for loc in error.get("loc", []) if loc != "body")
                parts.append(f"{field}: {error.get('msg', error)}" if field else str(error.get("msg", error)))
            else:
                parts.append(str(error))

        return "; ".join(parts)

    return str(detail)


def send_url(url: str, server: str | None = None, lyrics_only: bool | None = None) -> dict[str, str | int]:
    """Ask the server to queue a TIDAL URL and start downloading it.

    Args:
        url (str): TIDAL track, album, playlist, mix, video or artist URL.
        server (str | None, optional): Server base URL. Defaults to None (see ``server_base_url``).
        lyrics_only (bool | None, optional): True to save only the ``.lrc`` lyrics files. Defaults to None,
            which uses the server's ``lyrics_only`` setting.

    Returns:
        dict[str, str | int]: Server reply with ``media_type``, ``media_id``, ``title``, ``lyrics_only`` and
            ``queue_size``.

    Raises:
        RemoteDownloadError: When the server is unreachable or rejects the URL.
    """
    payload: dict[str, object] = {"url": url}
    if lyrics_only is not None:
        payload["lyrics_only"] = lyrics_only

    return _call_server("POST", "/api/download/url", server, payload)


def get_settings(server: str | None = None) -> dict[str, object]:
    """Fetch the server's download settings.

    Args:
        server (str | None, optional): Server base URL. Defaults to None (see ``server_base_url``).

    Returns:
        dict[str, object]: Settings by name.

    Raises:
        RemoteDownloadError: When the server is unreachable or answers with an error.
    """
    return _call_server("GET", "/api/settings", server)


def update_settings(changes: dict[str, object], server: str | None = None) -> dict[str, object]:
    """Change only the given server settings; the others stay as they are.

    Args:
        changes (dict[str, object]): Settings to change. Text values such as ``"true"`` or ``"3"`` are
            converted by the server to the setting's type.
        server (str | None, optional): Server base URL. Defaults to None (see ``server_base_url``).

    Returns:
        dict[str, object]: All settings after the change.

    Raises:
        RemoteDownloadError: When the server is unreachable, or rejects a key or value.
    """
    return _call_server("PATCH", "/api/settings", server, changes)
