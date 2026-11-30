#!/usr/bin/env python3
"""Create a release for a tag and attach the built CLI files, on GitHub or Forgejo.

Run from CI after ``poetry build``. Uses only the standard library so it works on
any runner image with Python 3. The forge is detected from ``GITHUB_SERVER_URL``,
which both GitHub Actions and Forgejo Actions set.

Usage:
    RELEASE_TOKEN=... python3 scripts/publish_release.py v2.3.0 dist/

Environment:
    RELEASE_TOKEN: Token allowed to create releases.
    GITHUB_SERVER_URL: ``https://github.com`` or the Forgejo base URL.
    GITHUB_REPOSITORY: ``owner/repo``.
"""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path

GITHUB_URL: str = "https://github.com"
REQUESTS_TIMEOUT_SEC: int = 120


@dataclass(frozen=True)
class Forge:
    """Endpoints and auth style for one forge."""

    api: str
    uploads: str
    auth_scheme: str
    is_github: bool


def forge_for(server_url: str, repository: str) -> Forge:
    """Return the API endpoints for the forge that runs this workflow.

    Args:
        server_url (str): ``GITHUB_SERVER_URL``.
        repository (str): ``owner/repo``.

    Returns:
        Forge: Release API base, asset upload base and auth scheme.
    """
    server = server_url.rstrip("/")
    if server == GITHUB_URL:
        return Forge(
            api=f"https://api.github.com/repos/{repository}",
            uploads=f"https://uploads.github.com/repos/{repository}",
            auth_scheme="Bearer",
            is_github=True,
        )

    api = f"{server}/api/v1/repos/{repository}"

    return Forge(api=api, uploads=api, auth_scheme="token", is_github=False)


def changelog_section(changelog: str, tag: str) -> str:
    """Return the CHANGELOG.md body under ``# <tag>``.

    Args:
        changelog (str): CHANGELOG.md text.
        tag (str): Release tag, such as ``v2.3.0``.

    Returns:
        str: The section text, or a short default when the tag has no section.
    """
    lines = changelog.splitlines()
    body: list[str] = []
    inside = False
    for line in lines:
        if line.startswith("# "):
            if inside:
                break
            inside = line[2:].strip() == tag
            continue
        if inside:
            body.append(line)

    text = "\n".join(body).strip()

    return text or f"Release {tag}."


def _request(
    forge: Forge, token: str, method: str, url: str, data: bytes | None = None, content_type: str = "application/json"
) -> dict:
    """Send an API request and return the decoded JSON reply.

    Args:
        forge (Forge): Target forge.
        token (str): API token.
        method (str): HTTP method.
        url (str): Full URL.
        data (bytes | None, optional): Request body. Defaults to None.
        content_type (str, optional): Body content type. Defaults to JSON.

    Returns:
        dict: Decoded JSON reply.

    Raises:
        urllib.error.HTTPError: When the forge rejects the request.
    """
    headers = {"Authorization": f"{forge.auth_scheme} {token}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = content_type

    request = urllib.request.Request(url, data=data, method=method, headers=headers)  # noqa: S310
    with urllib.request.urlopen(request, timeout=REQUESTS_TIMEOUT_SEC) as response:  # noqa: S310
        return json.loads(response.read() or b"{}")


def get_or_create_release(forge: Forge, token: str, tag: str, notes: str) -> dict:
    """Return the release for ``tag``, creating it when missing.

    Args:
        forge (Forge): Target forge.
        token (str): API token.
        tag (str): Release tag.
        notes (str): Release body for a new release.

    Returns:
        dict: Release object with ``id`` and ``assets``.
    """
    try:
        return _request(forge, token, "GET", f"{forge.api}/releases/tags/{urllib.parse.quote(tag)}")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise

    payload = json.dumps({"tag_name": tag, "name": tag, "body": notes}).encode()

    return _request(forge, token, "POST", f"{forge.api}/releases", payload)


def upload_asset(forge: Forge, token: str, release_id: int, path_file: Path) -> None:
    """Attach one file to a release.

    Args:
        forge (Forge): Target forge.
        token (str): API token.
        release_id (int): Release id.
        path_file (Path): File to upload.
    """
    name = urllib.parse.quote(path_file.name)
    url = f"{forge.uploads}/releases/{release_id}/assets?name={name}"
    content = path_file.read_bytes()

    if forge.is_github:
        _request(forge, token, "POST", url, content, "application/octet-stream")

        return

    # Forgejo takes the file as a multipart "attachment" field.
    boundary = uuid.uuid4().hex
    body = (
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="attachment"; filename="{path_file.name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
        + content
        + f"\r\n--{boundary}--\r\n".encode()
    )
    _request(forge, token, "POST", url, body, f"multipart/form-data; boundary={boundary}")


def main(argv: list[str]) -> int:
    """Publish the release.

    Args:
        argv (list[str]): ``[tag, dist_dir]``.

    Returns:
        int: Process exit code.
    """
    if len(argv) != 2:
        print("usage: publish_release.py <tag> <dist_dir>", file=sys.stderr)

        return 2

    tag, dist_dir = argv
    token = os.environ.get("RELEASE_TOKEN", "")
    server_url = os.environ.get("GITHUB_SERVER_URL", GITHUB_URL)
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if not token or not repository:
        print("RELEASE_TOKEN and GITHUB_REPOSITORY must be set", file=sys.stderr)

        return 2

    files = sorted(path for path in Path(dist_dir).iterdir() if path.is_file())
    if not files:
        print(f"No files to upload in {dist_dir}", file=sys.stderr)

        return 1

    forge = forge_for(server_url, repository)
    notes = changelog_section(Path("CHANGELOG.md").read_text(encoding="utf-8"), tag)
    release = get_or_create_release(forge, token, tag, notes)
    existing = {asset.get("name") for asset in release.get("assets") or []}

    for path_file in files:
        if path_file.name in existing:
            print(f"Skip {path_file.name}: already attached")
            continue
        upload_asset(forge, token, int(release["id"]), path_file)
        print(f"Uploaded {path_file.name}")

    print(f"Release {tag} is published on {server_url}/{repository}/releases")

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
