"""Update the installed ``tidal-dl-ng`` CLI from a GitHub release.

``tidal-dl-ng update`` looks up the latest release, or one given tag, takes the wheel attached to it,
and reinstalls the CLI in place with whichever tool installed it:

- ``uv tool install``: ``uv tool install --force <wheel>``.
- ``pipx`` or a plain virtual environment: ``python -m pip install --upgrade <wheel>`` with the CLI's own
  interpreter.
- An environment without pip, such as one made by ``uv venv``: ``uv pip install --python <interpreter>``.

A source checkout (``poetry install``) is never overwritten: update it with ``git pull``.
"""

import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import requests

ENV_UPDATE_REPO: str = "TIDAL_DL_NG_UPDATE_REPO"
DEFAULT_UPDATE_REPO: str = "rgnet1/tidal-dl"
PACKAGE_NAME: str = "tidal-dl-ng"
GITHUB_API: str = "https://api.github.com"
REQUESTS_TIMEOUT_SEC: tuple[int, int] = (5, 30)


class UpdateError(Exception):
    """The release could not be found or the CLI could not be reinstalled."""


@dataclass(frozen=True)
class Release:
    """A GitHub release that carries a CLI wheel."""

    tag: str
    version: tuple[int, ...]
    wheel_url: str
    html_url: str


def update_repository() -> str:
    """Return the GitHub ``owner/repo`` that releases come from.

    Returns:
        str: ``$TIDAL_DL_NG_UPDATE_REPO``, else ``rgnet1/tidal-dl``.
    """
    return (os.environ.get(ENV_UPDATE_REPO) or DEFAULT_UPDATE_REPO).strip().strip("/")


def parse_version(text: str) -> tuple[int, ...]:
    """Turn ``v2.3.0`` or ``2.3.0`` into ``(2, 3, 0)``.

    Args:
        text (str): Version or tag.

    Returns:
        tuple[int, ...]: Numeric parts, or ``()`` when the text holds no version.
    """
    match = re.match(r"v?(\d+(?:\.\d+)*)", text.strip())

    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def fetch_release(tag: str | None = None, repository: str | None = None) -> Release:
    """Look up a release and the wheel attached to it.

    Args:
        tag (str | None, optional): Release tag such as ``v2.3.0``. Defaults to None, the latest release.
        repository (str | None, optional): ``owner/repo``. Defaults to None (see ``update_repository``).

    Returns:
        Release: Tag, version and wheel download URL.

    Raises:
        UpdateError: When GitHub cannot be reached, the release does not exist, or it has no wheel.
    """
    repo = repository or update_repository()
    if tag:
        tag = tag if tag.startswith("v") else f"v{tag}"
        url = f"{GITHUB_API}/repos/{repo}/releases/tags/{tag}"
    else:
        url = f"{GITHUB_API}/repos/{repo}/releases/latest"

    try:
        with requests.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=REQUESTS_TIMEOUT_SEC) as r:
            if r.status_code == 404:
                raise UpdateError(f"No release {tag or 'found'} in {repo}")
            r.raise_for_status()
            data = r.json()
    except (requests.RequestException, ValueError) as e:
        raise UpdateError(f"Could not read {url}: {e}") from e

    tag_name = str(data.get("tag_name", ""))
    wheels = [
        asset["browser_download_url"]
        for asset in data.get("assets") or []
        if str(asset.get("name", "")).endswith(".whl") and asset.get("browser_download_url")
    ]
    if not wheels:
        raise UpdateError(f"Release {tag_name} in {repo} has no wheel attached")

    return Release(
        tag=tag_name,
        version=parse_version(tag_name),
        wheel_url=wheels[0],
        html_url=str(data.get("html_url", "")),
    )


def installed_version() -> tuple[int, ...]:
    """Return the running CLI version.

    Returns:
        tuple[int, ...]: Version parts, or ``()`` when unknown.
    """
    from tidal_dl_ng import __version__

    return parse_version(__version__)


def is_source_checkout() -> bool:
    """Return whether the CLI runs from a source checkout instead of an installed wheel.

    Returns:
        bool: True when the package files are outside this interpreter's environment, or are installed editable.
    """
    path_package = Path(__file__).resolve().parent
    if not path_package.is_relative_to(Path(sys.prefix).resolve()):
        return True

    try:
        direct_url = importlib.metadata.distribution(PACKAGE_NAME).read_text("direct_url.json") or ""
    except importlib.metadata.PackageNotFoundError:
        return True

    try:
        info = json.loads(direct_url) if direct_url else {}
    except ValueError:
        info = {}

    return bool(isinstance(info, dict) and (info.get("dir_info") or {}).get("editable"))


def install_command(wheel_url: str, reinstall: bool = False) -> list[str]:
    """Return the command that reinstalls the CLI from ``wheel_url`` the way it was installed.

    Args:
        wheel_url (str): Wheel download URL.
        reinstall (bool, optional): Reinstall even when the same version is installed. Defaults to False.

    Returns:
        list[str]: Command and arguments.

    Raises:
        UpdateError: When neither pip nor uv is available to install with.
    """
    prefix = Path(sys.prefix)
    uv = shutil.which("uv")
    python_version = f"{sys.version_info.major}.{sys.version_info.minor}"

    # uv tool: reinstall through uv so its receipt points at the new wheel.
    if (prefix / "uv-receipt.toml").is_file() and uv:
        return [uv, "tool", "install", "--force", "--python", python_version, wheel_url]

    # pipx and plain venvs: use the CLI's own interpreter, which keeps the same environment.
    if importlib.util.find_spec("pip") is not None:
        extra = ["--force-reinstall", "--no-deps"] if reinstall else []

        return [sys.executable, "-m", "pip", "install", "--upgrade", "--quiet", *extra, wheel_url]

    if uv:
        extra = ["--reinstall-package", PACKAGE_NAME] if reinstall else []

        return [uv, "pip", "install", "--python", sys.executable, "--upgrade", *extra, wheel_url]

    raise UpdateError(f"Neither pip nor uv is available. Reinstall by hand from {wheel_url}")


def install(wheel_url: str, reinstall: bool = False) -> list[str]:
    """Reinstall the CLI from ``wheel_url``.

    Args:
        wheel_url (str): Wheel download URL.
        reinstall (bool, optional): Reinstall even when the same version is installed. Defaults to False.

    Returns:
        list[str]: The command that ran.

    Raises:
        UpdateError: When the installer fails.
    """
    command = install_command(wheel_url, reinstall)
    try:
        completed = subprocess.run(command, check=False)  # noqa: S603
    except OSError as e:
        raise UpdateError(f"Could not run {command[0]}: {e}") from e

    if completed.returncode != 0:
        raise UpdateError(f"{' '.join(command)} exited with code {completed.returncode}")

    return command


def format_version(version: tuple[int, ...]) -> str:
    """Return ``(2, 3, 0)`` as ``2.3.0``.

    Args:
        version (tuple[int, ...]): Version parts.

    Returns:
        str: Dotted version, or ``unknown`` when empty.
    """
    return ".".join(str(part) for part in version) if version else "unknown"
