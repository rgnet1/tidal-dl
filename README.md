# Tidal DL Pro

[![Release](https://img.shields.io/github/v/release/rgnet1/tidal-dl)](https://github.com/rgnet1/tidal-dl/releases)
[![Docker](https://img.shields.io/docker/v/rgnet1/tidal-dl/latest)](https://hub.docker.com/r/rgnet1/tidal-dl)
[![License](https://img.shields.io/github/license/rgnet1/tidal-dl)](https://github.com/rgnet1/tidal-dl/blob/master/LICENSE)

**Tidal DL Pro** is a browser-based TIDAL downloader. Run it in Docker, sign in to TIDAL once, then search, browse your library, and download from any device on your network.

**A paid TIDAL subscription is required.** Audio quality goes up to Hi-Res Lossless (24-bit / 192 kHz) when available.

## Features

- **Search** tracks, albums, artists, playlists, and videos — or paste a TIDAL URL
- **Your TIDAL library** — playlists, mixes, and favorites in the sidebar
- **Download queue** with live progress over WebSocket
- **Settings** for download engine, audio/video quality, lyrics, and FLAC extraction
- **Lyrics only** — save just the `.lrc` lyrics files, without audio, for tracks that have lyrics
- **Dark / light mode**
- **Command-line client** — `tidal-dl-ng --url <link>` sends a TIDAL link to the server from any computer on your network

## Quick start (Docker Hub)

The published image is **[`rgnet1/tidal-dl:latest`](https://hub.docker.com/r/rgnet1/tidal-dl)** on Docker Hub. You do **not** need to clone this repo or build anything locally.

### Option A — Docker Compose (recommended)

Create a folder for persistent data, download the compose file, and start:

```bash
mkdir -p tidal-dl-pro/config tidal-dl-pro/downloads
cd tidal-dl-pro

curl -fsSLO https://raw.githubusercontent.com/rgnet1/tidal-dl/master/docker-compose.yml

docker compose pull
docker compose up -d
```

Open **http://localhost:8001**, click **Login to TIDAL**, complete OAuth, then search or browse your library.

To update to the latest image later:

```bash
docker compose pull && docker compose up -d
```

### Option B — `docker pull` and `docker run`

```bash
docker pull rgnet1/tidal-dl:latest

mkdir -p config downloads
docker run -d \
  --name tidal-dl-pro-web \
  -p 8001:8000 \
  -e PUID=1000 \
  -e PGID=1000 \
  -v "$(pwd)/config:/config" \
  -v "$(pwd)/downloads:/downloads" \
  --restart unless-stopped \
  rgnet1/tidal-dl:latest
```

Open **http://localhost:8001**.

### Common commands

| Action | Command |
| --- | --- |
| View logs | `docker compose logs -f tidal-dl-pro-web` |
| Stop | `docker compose down` |
| Update image | `docker compose pull && docker compose up -d` |
| Check health | `curl -sf http://localhost:8001/api/status` |

## Docker Compose file

The repo's `docker-compose.yml` pulls the published image — it does **not** build locally:

```yaml
services:
  tidal-dl-pro-web:
    image: rgnet1/tidal-dl:latest   # pulled from Docker Hub
    pull_policy: always             # check for updates on every `docker compose up`
    container_name: tidal-dl-pro-web
    ports:
      - "${TIDAL_DL_PRO_PORT:-8001}:8000"
    environment:
      PUID: "${PUID:-1000}"
      PGID: "${PGID:-1000}"
    volumes:
      - ./config:/config
      - ./downloads:/downloads
    restart: unless-stopped
```

**Image:** `rgnet1/tidal-dl:latest` — always use the `:latest` tag unless you are pinning a specific version.

**Port mapping:** the app listens on port `8000` inside the container and is published on host port **8001** by default. Override with `TIDAL_DL_PRO_PORT`:

```bash
TIDAL_DL_PRO_PORT=8080 docker compose up -d
```

**Volumes:**

| Host path | Container path | What it stores |
| --- | --- | --- |
| `./config` | `/config` | OAuth tokens, settings, and per-engine config mirrors |
| `./downloads` | `/downloads` | Downloaded audio and video files |

Both directories must exist (or are created with `mkdir -p`) before first run. Data survives `docker compose down` and image updates as long as these bind mounts stay in place.

**Health check:** Docker polls `/api/status` every 30 seconds. If the container is unhealthy, check logs with `docker compose logs tidal-dl-pro-web`.

## Configuration

Set these in a `.env` file next to `docker-compose.yml`, or export them in your shell:

| Variable | Default | Purpose |
| --- | --- | --- |
| `TIDAL_DL_PRO_PORT` | `8001` | Host port mapped to the web UI |
| `PUID` | `1000` | UID the container runs as — set to `id -u` on Linux if files end up owned by root |
| `PGID` | `1000` | GID to run as — set to `id -g` on Linux |
| `ACTIVE_ENGINE` | _(unset)_ | Force engine on boot: `tidal-dl-ng` or `tiddl`; overridden once you change it in Settings |

On first boot the entrypoint remaps the container user to `PUID:PGID` and chowns `/config`. Your TIDAL OAuth token lives at `./config/tidal_dl_ng/token.json` on the host.

## Web UI settings

Open the gear icon (top-right):

- **Download engine** — `tidal-dl-ng` (default; full library + mixes) or `tiddl` (experimental). Tokens are mirrored so you can switch without logging in again.
- **Audio quality** — Low up to Hi-Res Lossless (requires TIDAL HiFi Plus)
- **Video quality** — 360p–1080p
- **Skip existing**, **download delay**, and concurrency
- **Metadata** — embed lyrics, save `.lrc` files, FLAC extraction (FFmpeg is bundled in the image)
- **Lyrics only (.lrc, no audio)** — queued items save only their `.lrc` files, where the audio would go. Tracks without lyrics on TIDAL are skipped, and the queue shows how many were saved.

## API

Interactive docs: **http://localhost:8001/docs**

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/status` | Health and auth state |
| `POST` | `/api/auth/login` | Start TIDAL OAuth |
| `POST` | `/api/search` | Search TIDAL |
| `GET` | `/api/library/lists` | Playlists, mixes, favorites |
| `POST` | `/api/download/add` | Queue items |
| `POST` | `/api/download/start` | Start the queue |
| `POST` | `/api/download/url` | Queue a TIDAL URL and start downloading (`{"url": "...", "lyrics_only": true}`; `lyrics_only` is optional) |
| `GET`/`PUT` | `/api/settings` | Read or update settings |
| `PATCH` | `/api/settings` | Change only the settings given, e.g. `{"quality_audio": "LOSSLESS"}` |
| WebSocket | `/ws` | Live download progress |

## Command-line client

`tidal-dl-ng` sends TIDAL links from any computer on your network to the running server. The server downloads them with its own TIDAL login and the settings saved in the web UI, just as if you had queued them there. The client needs no TIDAL login.

### Install the CLI

You need Python 3.12 or 3.13. Each [release](https://github.com/rgnet1/tidal-dl/releases) attaches a wheel (`.whl`). Install it with [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/), which keep the CLI in its own environment:

```bash
# uv (downloads Python 3.13 for the tool if you don't have it)
uv tool install --python 3.13 https://github.com/rgnet1/tidal-dl/releases/download/v2.3.0/tidal_dl_ng-2.3.0-py3-none-any.whl

# or pipx
pipx install --python python3.13 https://github.com/rgnet1/tidal-dl/releases/download/v2.3.0/tidal_dl_ng-2.3.0-py3-none-any.whl

# or the latest code on master, straight from git
uv tool install --python 3.13 git+https://github.com/rgnet1/tidal-dl.git
```

Replace `v2.3.0` and `2.3.0` with the release you want. Once installed, `tidal-dl-ng update` keeps it current (see below). On a Forgejo mirror, the wheel URL has the same shape: `https://<forgejo-host>/<owner>/tidal-dl/releases/download/v2.3.0/tidal_dl_ng-2.3.0-py3-none-any.whl`.

Check it installed:

```bash
tidal-dl-ng --version
```

### Point it at your server (once)

```bash
tidal-dl-ng setup 192.168.1.10:8001     # or run `tidal-dl-ng setup` and type the address when asked
```

This saves the address in `~/.tidal-dl-ng/config.json`, then checks that the server answers and is logged in to TIDAL. If the server can't be reached it still saves the address but exits with code 1. Add `--no-check` to save without contacting it. Scripts and AI agents can run the one-line form directly, without editing any files.

### Download a link

```bash
tidal-dl-ng --url https://tidal.com/browse/album/251380836
# Queued album "<title>" (queue size: 1).
```

Track, album, playlist, mix, video and artist links all work. Watch progress in the web UI.

To save only the lyrics, add `--lyrics-only`. Each `.lrc` file goes where the audio file would go, so it lines up with audio you already have or download later. No audio is downloaded, and tracks without lyrics on TIDAL are skipped:

```bash
tidal-dl-ng --url https://tidal.com/browse/album/251380836 --lyrics-only
# Queued lyrics for album "<title>" (queue size: 1).
```

Without the flag, the server's **Lyrics only** setting decides; `--with-audio` forces a normal download when that setting is on.

The server address comes from, in order: `--server http://host:port`, the `TIDAL_DL_SERVER` environment variable, the address saved by `setup`, and finally `http://localhost:8001`.

Without the CLI, `curl` does the same:

```bash
curl -X POST http://192.168.1.10:8001/api/download/url -H 'Content-Type: application/json' \
  -d '{"url": "https://tidal.com/browse/track/12345"}'
```

The endpoint has no authentication, so keep the server on your home network.

### Change the server's settings

The settings from the web UI's gear menu can be read and changed from the CLI. `set` sends only the one setting you name, so the others stay as they are.

```bash
tidal-dl-ng remote get                              # every setting, one `name = value` per line
tidal-dl-ng remote get quality_audio                # just the value, for scripts
tidal-dl-ng remote set quality_audio LOSSLESS
tidal-dl-ng remote set skip_existing false
tidal-dl-ng remote set downloads_concurrent_max 2
tidal-dl-ng remote set path_template_track "Singles/{Artist} - {Track}"
```

Audio quality is `LOW`, `HIGH`, `LOSSLESS` or `HI_RES_LOSSLESS`. Video quality is `360`, `480`, `720` or `1080`. The engine is `tidal-dl-ng` or `tiddl`. An unknown setting or a bad value is refused with exit code 1, and nothing changes. Both commands use the same server as `--url` and take `--server` too.

### Update the CLI

```bash
tidal-dl-ng update --check     # is a newer release out?
tidal-dl-ng update             # install it in place
tidal-dl-ng update --tag v2.3.0   # install a specific release (also downgrades)
```

`update` downloads the wheel from the latest [GitHub release](https://github.com/rgnet1/tidal-dl/releases) and reinstalls the CLI with the tool that installed it: `uv tool install --force` for uv, or the CLI's own pip for pipx and virtual environments. Add `--force` to reinstall the same version. Set `TIDAL_DL_NG_UPDATE_REPO=owner/repo` to update from a fork. A source checkout is not touched; use `git pull` there.

## Troubleshooting

**Port already in use**

```bash
TIDAL_DL_PRO_PORT=8002 docker compose up -d
```

**Wrong file ownership on `./config` or `./downloads`**

```bash
PUID=$(id -u) PGID=$(id -g) docker compose up -d
```

**Container won't start**

```bash
docker compose logs tidal-dl-pro-web
docker compose pull && docker compose up -d
```

**Pulling a stale image**

Force Docker to fetch the latest from Hub:

```bash
docker compose pull --ignore-buildable
docker compose up -d
```

**FLAC extraction failed**

FFmpeg is included in the image. If extraction still fails, check the download logs in the web UI queue panel.

## Building locally (developers)

Only needed if you are modifying the source code. Clone the repo and use `docker-compose.build.yml`:

```bash
git clone https://github.com/rgnet1/tidal-dl.git
cd tidal-dl

mkdir -p config downloads
docker compose -f docker-compose.build.yml up -d --build
```

### Releasing the CLI

Pushing a `v*` tag runs `.github/workflows/cli-release.yml`. It checks the tag matches the version in `pyproject.toml`, runs the tests, builds the wheel and sdist, smoke-tests the wheel, and publishes a release with both files attached. The release notes come from the matching `# vX.Y.Z` section of `CHANGELOG.md`.

```bash
git tag v2.3.0 && git push origin v2.3.0
```

Running the workflow by hand from the Actions tab builds and tests without publishing. The same workflow runs on Forgejo Actions, which reads `.github/workflows/` when the repo has no `.forgejo/workflows/`. It needs a runner with the `ubuntu-24.04` label, and if the automatic token can't create releases, a `RELEASE_TOKEN` secret.

## Disclaimer

- For educational purposes only.
- Do not use this to distribute or pirate music.
- It may be illegal to use this application in your country.

## Credits

Built on [tidal-dl-ng](https://github.com/exislow/tidal-dl-ng) by @exislow.
