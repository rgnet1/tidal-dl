# v2.5.0

Lyrics-only downloads.

- New **Lyrics only (.lrc, no audio)** setting in the web UI. Queued items save only their `.lrc` lyrics files, where the audio file would go, so they line up with audio downloaded before or later. Synced lyrics are preferred; tracks without lyrics on TIDAL are skipped, and the queue shows a "Lyrics" badge and how many were saved.
- `tidal-dl-ng --url <link> --lyrics-only` does the same for one link (`--with-audio` overrides the setting). The setting can also be changed with `tidal-dl-ng remote set lyrics_only true`.
- `POST /api/download/url` and `POST /api/download/add` take an optional `lyrics_only`; the setting is `lyrics_only` in `/api/settings`.
- `tidal-dl-ng --server X remote get|set` now uses that server; before, only `remote ... --server X` did.

# v2.4.0

The CLI can update itself and change the server's settings.

- `tidal-dl-ng update` reinstalls the CLI in place from the wheel on the latest GitHub release, using uv or pip, whichever installed it. `--check` only reports, `--tag vX.Y.Z` picks a release, and `--force` reinstalls the same version.
- `tidal-dl-ng remote get [name]` shows the server's download settings, and `tidal-dl-ng remote set <name> <value>` changes one of them, leaving the rest untouched.
- New `PATCH /api/settings` endpoint that changes only the keys sent and returns all settings. Unknown keys are refused (422); text values such as `"false"` or `"3"` are converted.
- `PUT /api/settings` now refuses an unknown `active_engine` (400) instead of ignoring it. `PUT` and `PATCH` share one validation path.

# v2.3.0

Command-line client: send a TIDAL link to the server from any computer on your network.

- `tidal-dl-ng setup <host:port>` saves the server address to `~/.tidal-dl-ng/config.json` and checks that the server is reachable and logged in to TIDAL. With no address it asks for one.
- `tidal-dl-ng --url <tidal url>` queues the link on the server and starts it, using the server's TIDAL login and saved settings. `--server` and `TIDAL_DL_SERVER` override the saved address.
- New `POST /api/download/url` endpoint (`{"url": "..."}`) that queues and starts a TIDAL link in one call.
- New CLI release workflow (`.github/workflows/cli-release.yml`): a `v*` tag runs the tests, builds the wheel and sdist, and publishes a release on GitHub or Forgejo. The README explains how to install the CLI with uv or pipx.
- Dependencies updated to their latest releases, with no known vulnerabilities (pip-audit). Notable bumps: typer 0.29, pycryptodome 4.6, pydantic 2.14, requests 2.34, PySide6 6.12; in the Docker image, fastapi 0.165 and uvicorn 0.55. The pre-commit hooks were updated (ruff 0.17, pre-commit-hooks 6.0).
- Fixed a `.gitignore` rule that kept tiddl's `cli/commands/download/` source out of the repo.
- Fixed the first download-progress update being dropped on a machine booted less than a few seconds before (seen on fresh CI runners).

# v2.2.1

Security and reliability release.

- Cleared all 75 open Dependabot alerts: removed the unused Pillow dev dependency, bumped urllib3, certifi, virtualenv, filelock, pylint, and black, and repaired `poetry.lock` (requests-cache was missing from it).
- Fixed Tidal login after logout: the singleton session is rebuilt instead of deleted, so `/api/auth/logout` and subsequent logins no longer return 500.
- Added regression tests for HTTP retry/streaming, requests-cache, certifi TLS, and the Tidal logout/reload cycle.
- CI: moved GitHub Actions to their Node 24 releases, removed the invalid `setup-qemu` `version` input, pinned runners to `ubuntu-24.04`, added least-privilege workflow permissions, and dropped `linux/arm/v7` from the development image.

# v2.2.0

Lossless and hi-res downloads use TIDAL's v2 track-manifest API, and both engine codebases live in this repo.

- The old playback endpoint only returns AAC. Lossless, hi-res, and Atmos now request `https://openapi.tidal.com/v2/trackManifests/{id}`.
- tidal-dl-ng source is in `engines/tidal-dl-pro/`. tiddl 3.4.4 (Apache-2.0) is in `engines/tidal-dl/`.
- The same queued item is fetched once per process, even when skip-existing is off.
- The activity log no longer stores the same line twice.
- The search box remembers the last 15 queries. Focus shows the newest four, with a scrollbar and a per-row remove button.

# v2.1.0

Web UI release. Audio is saved as FLAC on both engines, albums keep their track order, and the queue shows live logs and per-song progress.

- Hi-Res is requested only when that track offers it. 16-bit tracks are requested as CD lossless instead of falling back to AAC.
- Successful audio downloads are always `.flac`. FLAC inside an MP4 is remuxed. A lossy stream is transcoded and badged Low.
- Queue items show Hi-Res, CD, or Low. A toast explains when the file is below the requested quality.
- New installs default to Hi-Res when available. Existing quality settings are left alone.
- tiddl album downloads use the album path template, so files land in the album folder with track numbers.
- The search bar accepts TIDAL links (`tidal.com` and `listen.tidal.com`, including `/browse/` and share suffixes).
- The queue panel has an activity log. Copy is shown only while that log has lines.
- Album progress advances once per finished song and shows `done / total` tracks. A single track still follows byte progress.
- The queue panel width can be dragged on desktop and is remembered for the browser tab session.

# v0.4.11

- Fixes regarding empty metadata tags (also fixes #1).
- CLI downloader extended to handle playlists and mixes.
- `Download.track()` now handles logger functions.
- GUI build for macOS and asset upload.

# v0.4.9

- Fixed: Exception on missing file read (config, token) instead of creation.

# v0.4.8

- Fixed: GUI dependencies are treated as extra now (pip).

# v0.4.7

- Fixed: GUI dependencies are treated as extra now (pip).

# v0.4.6

- GUI dependencies are treated as extra now (pip).

# v0.4.5

- Fixed "Mix" download.
- Fixed relative imports.
- Fixed PyPi build.
- Fixed crash on lyrics error.

# v0.4.2

- Added more basic features.

# v0.4.1

- Initial featured running version.
