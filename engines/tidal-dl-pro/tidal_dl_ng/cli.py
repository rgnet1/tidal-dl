#!/usr/bin/env python
import signal
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse

import typer
from rich.console import Console, Group
from rich.live import Live
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
)
from rich.table import Table

from tidal_dl_ng import __version__
from tidal_dl_ng.config import HandlingApp, Settings, Tidal
from tidal_dl_ng.constants import CTX_TIDAL, FAVORITES, MediaType
from tidal_dl_ng.download import Download
from tidal_dl_ng.helper.cli import parse_timestamp
from tidal_dl_ng.helper.path import get_format_template, path_file_settings
from tidal_dl_ng.helper.tidal import (
    all_artist_album_ids,
    get_tidal_media_id,
    get_tidal_media_type,
    instantiate_media,
    url_ending_clean,
)
from tidal_dl_ng.helper.wrapper import LoggerWrapped
from tidal_dl_ng.model.cfg import HelpSettings
from tidal_dl_ng.remote import (
    DEFAULT_SERVER,
    ENV_SERVER,
    RemoteDownloadError,
    check_server,
    get_settings,
    load_saved_server,
    save_server,
    send_url,
    update_settings,
)
from tidal_dl_ng.self_update import (
    UpdateError,
    fetch_release,
    format_version,
    install,
    installed_version,
    is_source_checkout,
)

app = typer.Typer(
    context_settings={"help_option_names": ["-h", "--help"]},
    add_completion=False,
    help="TIDAL downloader. Use --url to send a link to a Tidal DL Pro server on your network.",
)
app_dl_fav = typer.Typer(
    context_settings={"help_option_names": ["-h", "--help"]},
    add_completion=True,
    help="Download from a favorites collection.",
)

app_remote = typer.Typer(
    context_settings={"help_option_names": ["-h", "--help"]},
    add_completion=False,
    no_args_is_help=True,
    help="Read or change the download settings of the Tidal DL Pro server (the ones in its web UI).",
)

app.add_typer(app_dl_fav, name="dl_fav")
app.add_typer(app_remote, name="remote")

OPTION_SERVER = typer.Option(
    "--server",
    envvar=ENV_SERVER,
    help="Tidal DL Pro server. Defaults to the one saved by `tidal-dl-ng setup`.",
)


def version_callback(value: bool):
    """Callback to print version and exit if version flag is set.

    Args:
        value (bool): If True, prints version and exits.
    """
    if value:
        print(f"{__version__}")

        raise typer.Exit()


@app.callback(invoke_without_command=True)
def callback_app(
    ctx: typer.Context,
    version: Annotated[bool | None, typer.Option("--version", "-v", callback=version_callback, is_eager=True)] = None,
    url: Annotated[
        str | None,
        typer.Option(
            "--url",
            "-u",
            help="TIDAL URL to download on a Tidal DL Pro server, using the server's login and settings.",
        ),
    ] = None,
    server: Annotated[
        str | None,
        typer.Option(
            "--server",
            envvar=ENV_SERVER,
            help="Tidal DL Pro server for --url. Defaults to the one saved by `tidal-dl-ng setup`.",
        ),
    ] = None,
    lyrics_only: Annotated[
        bool | None,
        typer.Option(
            "--lyrics-only/--with-audio",
            help="With --url: save only the .lrc lyrics files (tracks without lyrics are skipped), or force a"
            " normal download. Defaults to the server's lyrics_only setting.",
        ),
    ] = None,
):
    """App callback to initialize context and handle the version and remote URL options.

    Args:
        ctx (typer.Context): Typer context object.
        version (bool | None, optional): Version flag. Defaults to None.
        url (str | None, optional): TIDAL URL to send to the server. Defaults to None.
        server (str | None, optional): Server base URL for ``url``. Defaults to None.
        lyrics_only (bool | None, optional): Save only lyrics for ``url``. Defaults to None (server setting).

    Raises:
        typer.Exit: After handling ``url``, or with code 1 when the server refuses it.
    """
    ctx.obj = {"tidal": None, "server": server}

    if url:
        _send_url_to_server(url, server, lyrics_only)

        raise typer.Exit()

    if ctx.invoked_subcommand is None:
        print(ctx.get_help())

        raise typer.Exit()


def _send_url_to_server(url: str, server: str | None, lyrics_only: bool | None = None) -> None:
    """Send a TIDAL URL to the server and print what it queued.

    Args:
        url (str): TIDAL URL.
        server (str | None): Server base URL, or None for the default.
        lyrics_only (bool | None, optional): Save only lyrics. Defaults to None (server setting).

    Raises:
        typer.Exit: With code 1 when the server is unreachable or refuses the URL.
    """
    try:
        result = send_url(url, server, lyrics_only)
    except RemoteDownloadError as e:
        print(f"Error: {e}", file=sys.stderr)

        raise typer.Exit(code=1) from e

    what = "lyrics for " if result.get("lyrics_only") else ""
    print(f"Queued {what}{result['media_type']} \"{result['title']}\" (queue size: {result['queue_size']}).")


def _handle_track_or_video(
    dl: Download, ctx: typer.Context, item: str, media: object, file_template: str, idx: int, urls_pos_last: int
) -> None:
    """Handle downloading a track or video item.

    Args:
        dl (Download): The Download instance.
        ctx (typer.Context): Typer context object.
        item (str): The URL or identifier of the item.
        media: The media object to download.
        file_template (str): The file template for saving the media.
        idx (int): The index of the item in the list.
        urls_pos_last (int): The last index in the URLs list.
    """
    settings = ctx.obj[CTX_TIDAL].settings
    download_delay: bool = bool(settings.data.download_delay and idx < urls_pos_last)

    dl.item(
        media=media,
        file_template=file_template,
        download_delay=download_delay,
        quality_audio=settings.data.quality_audio,
        quality_video=settings.data.quality_video,
    )


def _handle_album_playlist_mix_artist(
    ctx: typer.Context,
    dl: Download,
    handling_app: HandlingApp,
    media_type: MediaType,
    media: object,
    item_id: str,
    file_template: str,
) -> bool:
    """Handle downloading albums, playlists, mixes, or artist collections.

    Args:
        ctx (typer.Context): Typer context object.
        dl (Download): The Download instance.
        handling_app (HandlingApp): The HandlingApp instance.
        media_type (MediaType): The type of media (album, playlist, mix, or artist).
        media: The media object to download.
        item_id (str): The ID of the media item.
        file_template (str): The file template for saving the media.

    Returns:
        bool: False if aborted, True otherwise.
    """
    item_ids: list[str] = []
    settings = ctx.obj[CTX_TIDAL].settings

    if media_type == MediaType.ARTIST:
        media_type = MediaType.ALBUM
        item_ids += all_artist_album_ids(media)
    else:
        item_ids.append(item_id)

    for _item_id in item_ids:
        if handling_app.event_abort.is_set():
            return False

        dl.items(
            media_id=_item_id,
            media_type=media_type,
            file_template=file_template,
            video_download=settings.data.video_download,
            download_delay=settings.data.download_delay,
            quality_audio=settings.data.quality_audio,
            quality_video=settings.data.quality_video,
        )

    return True


def _process_url(
    dl: Download,
    ctx: typer.Context,
    handling_app: HandlingApp,
    url: str,
    idx: int,
    urls_pos_last: int,
) -> bool:
    """Process a single URL or ID for download.

    Args:
        dl (Download): The Download instance.
        ctx (typer.Context): Typer context object.
        handling_app (HandlingApp): The HandlingApp instance.
        url (str): The URL or identifier to process.
        idx (int): The index of the url in the list.
        urls_pos_last (int): The last index in the URLs list.

    Returns:
        bool: False if aborted, True otherwise.
    """
    settings = ctx.obj[CTX_TIDAL].settings

    if handling_app.event_abort.is_set():
        return False

    if "http" not in url:
        print(f"It seems like you have supplied an invalid URL: {url}")
        return True

    url_clean: str = url_ending_clean(url)

    media_type = get_tidal_media_type(url_clean)
    if not isinstance(media_type, MediaType):
        print(f"Could not determine media type for: {url_clean}")
        return True

    url_clean_id = get_tidal_media_id(url_clean)
    if not isinstance(url_clean_id, str):
        print(f"Could not determine media id for: {url_clean}")
        return True

    file_template = get_format_template(media_type, settings)
    if not isinstance(file_template, str):
        print(f"Could not determine file template for: {url_clean}")
        return True

    try:
        media = instantiate_media(ctx.obj[CTX_TIDAL].session, media_type, url_clean_id)
    except Exception:
        print(f"Media not found (ID: {url_clean_id}). Maybe it is not available anymore.")
        return True

    if media_type in [MediaType.TRACK, MediaType.VIDEO]:
        _handle_track_or_video(dl, ctx, url_clean, media, file_template, idx, urls_pos_last)
    elif media_type in [MediaType.ALBUM, MediaType.PLAYLIST, MediaType.MIX, MediaType.ARTIST]:
        return _handle_album_playlist_mix_artist(ctx, dl, handling_app, media_type, media, url_clean_id, file_template)
    return True


def _download(ctx: typer.Context, urls: list[str], try_login: bool = True) -> bool:
    """Invokes download function and tracks progress.

    Args:
        ctx (typer.Context): The typer context object.
        urls (list[str]): The list of URLs to download.
        try_login (bool, optional): If true, attempts to login to TIDAL. Defaults to True.

    Returns:
        bool: True if ran successfully.
    """
    if try_login:
        ctx.invoke(login, ctx)

    settings: Settings = ctx.obj[CTX_TIDAL].settings
    handling_app: HandlingApp = HandlingApp()

    progress: Progress = Progress(
        TextColumn("[progress.description]{task.description}"),
        SpinnerColumn(),
        BarColumn(),
        TaskProgressColumn(),
        refresh_per_second=20,
        auto_refresh=True,
        expand=True,
        transient=False,
    )

    progress_overall = Progress(
        TextColumn("[progress.description]{task.description}"),
        SpinnerColumn(),
        BarColumn(),
        TaskProgressColumn(),
        refresh_per_second=20,
        auto_refresh=True,
        expand=True,
        transient=False,
    )

    fn_logger = LoggerWrapped(progress.print)

    dl = Download(
        tidal_obj=ctx.obj[CTX_TIDAL],
        skip_existing=settings.data.skip_existing,
        path_base=settings.data.download_base_path,
        fn_logger=fn_logger,
        progress=progress,
        progress_overall=progress_overall,
        event_abort=handling_app.event_abort,
        event_run=handling_app.event_run,
    )

    progress_table = Table.grid()
    progress_table.add_row(progress)
    progress_table.add_row(progress_overall)
    progress_group = Group(progress_table)

    urls_pos_last = len(urls) - 1

    with Live(progress_group, refresh_per_second=20, vertical_overflow="visible"):
        try:
            for idx, item in enumerate(urls):
                if _process_url(dl, ctx, handling_app, item, idx, urls_pos_last) is False:
                    return False
        finally:
            progress.refresh()
            progress.stop()

    return True


@app.command(
    name="setup",
    help="Save the Tidal DL Pro server that --url sends links to (stored in ~/.tidal-dl-ng/config.json).",
)
def setup(
    server: Annotated[
        str | None,
        typer.Argument(help="Server address, e.g. 192.168.1.10:8001. Asked for when omitted."),
    ] = None,
    no_check: Annotated[bool, typer.Option("--no-check", help="Save without contacting the server.")] = False,
) -> None:
    """Save the Tidal DL Pro server that --url sends links to.

    Args:
        server (str | None, optional): Server address. Prompted for when None. Defaults to None.
        no_check (bool, optional): Skip the reachability check. Defaults to False.

    Raises:
        typer.Exit: With code 1 when the saved server cannot be reached.
    """
    if server is None:
        server = typer.prompt("Tidal DL Pro server address", default=load_saved_server() or DEFAULT_SERVER)

    path_config = save_server(server)
    server_saved = load_saved_server() or server
    print(f"Saved server {server_saved} to {path_config}")

    if no_check:
        return

    try:
        status = check_server(server_saved)
    except RemoteDownloadError as e:
        print(f"Warning: {e}. The address is saved; fix it with `tidal-dl-ng setup`.", file=sys.stderr)

        raise typer.Exit(code=1) from e

    login_state = (
        "logged in to TIDAL" if status.get("authenticated") else "NOT logged in to TIDAL (log in from the web UI)"
    )
    print(f"Server is reachable and {login_state}.")


def _format_setting(value: object) -> str:
    """Show a setting value the way ``remote set`` accepts it.

    Args:
        value (object): Setting value.

    Returns:
        str: ``true``/``false`` for booleans, else the value as text.
    """
    if isinstance(value, bool):
        return "true" if value else "false"

    return str(value)


def _remote_server(ctx: typer.Context, server: str | None) -> str | None:
    """Pick the server for a ``remote`` command.

    ``tidal-dl-ng --server X remote ...`` and ``tidal-dl-ng remote ... --server X`` both work; the option
    after ``remote`` wins when both are given.

    Args:
        ctx (typer.Context): Command context.
        server (str | None): The command's own ``--server`` (or ``$TIDAL_DL_SERVER``).

    Returns:
        str | None: Server address, or None for the saved default.
    """
    # Compared by name: Typer bundles its own click, so its ParameterSource enum is not click's.
    source = ctx.get_parameter_source("server")
    if source is not None and source.name == "COMMANDLINE":
        return server

    return (ctx.find_root().obj or {}).get("server") or server


@app_remote.command(name="get", help="Show all server settings, or the value of one.")
def remote_get(
    ctx: typer.Context,
    key: Annotated[str | None, typer.Argument(help="Setting name, e.g. quality_audio. All when omitted.")] = None,
    server: Annotated[str | None, OPTION_SERVER] = None,
) -> None:
    """Print the server's settings, or one value.

    Args:
        ctx (typer.Context): Command context.
        key (str | None, optional): Setting to print. Defaults to None (all, one ``key = value`` per line).
        server (str | None, optional): Server base URL. Defaults to None.

    Raises:
        typer.Exit: With code 1 when the server is unreachable or the key does not exist.
    """
    try:
        current = get_settings(_remote_server(ctx, server))
    except RemoteDownloadError as e:
        print(f"Error: {e}", file=sys.stderr)

        raise typer.Exit(code=1) from e

    if key is None:
        for name, value in current.items():
            print(f"{name} = {_format_setting(value)}")

        return

    if key not in current:
        print(f"Error: unknown setting {key!r}. Known: {', '.join(current)}", file=sys.stderr)

        raise typer.Exit(code=1)

    print(_format_setting(current[key]))


@app_remote.command(name="set", help="Change one server setting, e.g. `remote set quality_audio LOSSLESS`.")
def remote_set(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Setting name; see `tidal-dl-ng remote get`.")],
    value: Annotated[str, typer.Argument(help="New value. Booleans: true/false. Numbers: 3.")],
    server: Annotated[str | None, OPTION_SERVER] = None,
) -> None:
    """Change one setting on the server; the others are left as they are.

    Args:
        ctx (typer.Context): Command context.
        key (str): Setting name.
        value (str): New value; the server converts it to the setting's type.
        server (str | None, optional): Server base URL. Defaults to None.

    Raises:
        typer.Exit: With code 1 when the server is unreachable or rejects the key or value.
    """
    try:
        updated = update_settings({key: value}, _remote_server(ctx, server))
    except RemoteDownloadError as e:
        print(f"Error: {e}", file=sys.stderr)

        raise typer.Exit(code=1) from e

    print(f"{key} = {_format_setting(updated.get(key, value))}")


@app.command(name="update", help="Update this CLI to the latest GitHub release (or --tag), in place.")
def update(
    check: Annotated[bool, typer.Option("--check", help="Only report whether an update is available.")] = False,
    tag: Annotated[str | None, typer.Option("--tag", help="Install this release, e.g. v2.3.0.")] = None,
    force: Annotated[bool, typer.Option("--force", help="Reinstall even when already up to date.")] = False,
) -> None:
    """Reinstall the CLI from the wheel attached to a GitHub release.

    Args:
        check (bool, optional): Only report. Defaults to False.
        tag (str | None, optional): Release to install. Defaults to None (latest).
        force (bool, optional): Reinstall even when the version is the same or older. Defaults to False.

    Raises:
        typer.Exit: Code 1 when the release cannot be read or installed, or when running from a source checkout.
    """
    current = installed_version()

    try:
        release = fetch_release(tag)
    except UpdateError as e:
        print(f"Error: {e}", file=sys.stderr)

        raise typer.Exit(code=1) from e

    newer = bool(release.version) and release.version > current
    print(f"Installed: {format_version(current)}   Release {release.tag}: {format_version(release.version)}")

    if check:
        print("An update is available. Run `tidal-dl-ng update`." if newer else "Up to date.")

        return

    # A tag asks for that exact release, even an older one.
    if not (newer or force or (tag and release.version != current)):
        print("Up to date.")

        return

    if is_source_checkout():
        print("Running from a source checkout; update it with `git pull` instead.", file=sys.stderr)

        raise typer.Exit(code=1)

    print(f"Installing {release.wheel_url}")
    try:
        install(release.wheel_url, reinstall=force)
    except UpdateError as e:
        print(f"Error: {e}", file=sys.stderr)

        raise typer.Exit(code=1) from e

    print(f"Updated to {release.tag}.")


@app.command(name="cfg")
def settings_management(
    names: Annotated[list[str] | None, typer.Argument()] = None,
    editor: Annotated[
        bool, typer.Option("--editor", "-e", help="Open the settings file in your default editor.")
    ] = False,
) -> None:
    """Print or set an option, or open the settings file in an editor.

    Args:
        names (list[str] | None, optional): None (list all options), one (list the value only for this option) or two arguments (set the value for the option). Defaults to None.
        editor (bool, optional): If set, your default system editor will be opened. Defaults to False.
    """
    if editor:
        config_path: Path = Path(path_file_settings())

        if not config_path.is_file():
            config_path.write_text('{"version": "1.0.0"}')

        config_file_str = str(config_path)

        typer.launch(config_file_str)
    else:
        settings = Settings()
        d_settings = settings.data.to_dict()

        if names:
            if names[0] not in d_settings:
                print(f'Option "{names[0]}" is not valid!')
            elif len(names) == 1:
                print(f'{names[0]}: "{d_settings[names[0]]}"')
            elif len(names) > 1:
                settings.set_option(names[0], names[1])
                settings.save()
        else:
            help_settings: dict = HelpSettings().to_dict()
            table = Table(title=f"Config: {path_file_settings()}")
            table.add_column("Key", style="cyan", no_wrap=True)
            table.add_column("Value", style="magenta")
            table.add_column("Description", style="green")

            for key, value in sorted(d_settings.items()):
                table.add_row(key, str(value), help_settings[key])

            console = Console()
            console.print(table)


@app.command(name="login")
def login(ctx: typer.Context) -> bool:
    """Login to TIDAL and update context object.

    Args:
        ctx (typer.Context): Typer context object.

    Returns:
        bool: True if login was successful, False otherwise.
    """
    print("Let us check if you are already logged in... ", end="")

    settings = Settings()
    tidal = Tidal(settings)
    result = tidal.login(fn_print=print)
    ctx.obj[CTX_TIDAL] = tidal

    return result


@app.command(name="logout")
def logout() -> bool:
    """Logout from TIDAL.

    Returns:
        bool: True if logout was successful, False otherwise.
    """
    settings = Settings()
    tidal = Tidal(settings)
    result = tidal.logout()

    if result:
        print("You have been successfully logged out.")

    return result


@app.command(name="dl")
def download(
    ctx: typer.Context,
    urls: Annotated[list[str] | None, typer.Argument()] = None,
    file_urls: Annotated[
        Path | None,
        typer.Option(
            "--list",
            "-l",
            exists=True,
            file_okay=True,
            dir_okay=False,
            writable=False,
            readable=True,
            resolve_path=True,
            help="File with URLs to download. One URL per line.",
        ),
    ] = None,
) -> bool:
    """Download media from provided URLs or a file containing URLs.

    Args:
        ctx (typer.Context): Typer context object.
        urls (list[str] | None, optional): List of URLs to download. Defaults to None.
        file_urls (Path | None, optional): Path to file containing URLs. Defaults to None.

    Returns:
        bool: True if download was successful, False otherwise.
    """
    if not urls:
        # Read the text file provided.
        if file_urls:
            text: str = file_urls.read_text()
            urls = text.splitlines()
        else:
            print("Provide either URLs or a file containing URLs (one per line).")

            raise typer.Abort()

    return _download(ctx, urls)


@app_dl_fav.command(
    name="tracks",
    help="Download your favorite track collection.",
)
def download_fav_tracks(
    ctx: typer.Context,
    since: Annotated[
        str | None,
        typer.Option(
            "--since",
            "-s",
            help="Download only tracks added to favorites after this timestamp (UTC). Format: YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS or Unix timestamp.",
        ),
    ] = None,
) -> bool:
    """Download your favorite track collection.

    Args:
        ctx (typer.Context): Typer context object.
        since (str | None, optional): Timestamp filter (UTC) for incremental downloads. Defaults to None.

    Returns:
        bool: Download result.
    """
    # Method name
    func_name_favorites: str = FAVORITES["fav_tracks"]["function_name"]

    # Parse timestamp if provided
    since_datetime: datetime | None = None
    if since:
        since_datetime = parse_timestamp(since)

    return _download_fav_factory(ctx, func_name_favorites, since_datetime)


@app_dl_fav.command(
    name="artists",
    help="Download your favorite artist collection.",
)
def download_fav_artists(
    ctx: typer.Context,
    since: Annotated[
        str | None,
        typer.Option(
            "--since",
            "-s",
            help="Download only artists added to favorites after this timestamp (UTC). Format: YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS or Unix timestamp.",
        ),
    ] = None,
) -> bool:
    """Download your favorite artist collection.

    Args:
        ctx (typer.Context): Typer context object.
        since (str | None, optional): Timestamp filter (UTC) for incremental downloads. Defaults to None.

    Returns:
        bool: Download result.
    """
    # Method name
    func_name_favorites: str = FAVORITES["fav_artists"]["function_name"]

    # Parse timestamp if provided
    since_datetime: datetime | None = None
    if since:
        since_datetime = parse_timestamp(since)

    return _download_fav_factory(ctx, func_name_favorites, since_datetime)


@app_dl_fav.command(
    name="albums",
    help="Download your favorite album collection.",
)
def download_fav_albums(
    ctx: typer.Context,
    since: Annotated[
        str | None,
        typer.Option(
            "--since",
            "-s",
            help="Download only albums added to favorites after this timestamp (UTC). Format: YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS or Unix timestamp.",
        ),
    ] = None,
) -> bool:
    """Download your favorite album collection.

    Args:
        ctx (typer.Context): Typer context object.
        since (str | None, optional): Timestamp filter (UTC) for incremental downloads. Defaults to None.

    Returns:
        bool: Download result.
    """
    # Method name
    func_name_favorites: str = FAVORITES["fav_albums"]["function_name"]

    # Parse timestamp if provided
    since_datetime: datetime | None = None
    if since:
        since_datetime = parse_timestamp(since)

    return _download_fav_factory(ctx, func_name_favorites, since_datetime)


@app_dl_fav.command(
    name="videos",
    help="Download your favorite video collection.",
)
def download_fav_videos(
    ctx: typer.Context,
    since: Annotated[
        str | None,
        typer.Option(
            "--since",
            "-s",
            help="Download only videos added to favorites after this timestamp (UTC). Format: YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS or Unix timestamp.",
        ),
    ] = None,
) -> bool:
    """Download your favorite video collection.

    Args:
        ctx (typer.Context): Typer context object.
        since (str | None, optional): Timestamp filter (UTC) for incremental downloads. Defaults to None.

    Returns:
        bool: Download result.
    """
    # Method name
    func_name_favorites: str = FAVORITES["fav_videos"]["function_name"]

    # Parse timestamp if provided
    since_datetime: datetime | None = None
    if since:
        since_datetime = parse_timestamp(since)

    return _download_fav_factory(ctx, func_name_favorites, since_datetime)


def _download_fav_factory(ctx: typer.Context, func_name_favorites: str, since: datetime | None = None) -> bool:
    """Factory which helps to download items from the favorites collections.

    Args:
        ctx (typer.Context): Typer context object.
        func_name_favorites (str): Method name to call from `tidalapi` favorites object.
        since (datetime | None, optional): Only include items added after this timestamp. Defaults to None.

    Returns:
        bool: Download result.
    """
    ctx.invoke(login, ctx)
    func_favorites: Callable = getattr(ctx.obj[CTX_TIDAL].session.user.favorites, func_name_favorites)

    # Get all favorite items
    all_media: list = list(func_favorites())

    # Filter by timestamp if provided (only for items with user_date_added attribute)
    if since is not None:
        console: Console = Console()
        console.print(f"[cyan]Filtering favorites added since: {since.strftime('%Y-%m-%d %H:%M:%S')}[/cyan]")

        filtered_media: list = []
        for media in all_media:
            # Check if media has user_date_added attribute and it's after the since timestamp
            if hasattr(media, "user_date_added") and media.user_date_added is not None:
                if media.user_date_added >= since:
                    filtered_media.append(media)
            else:
                # If no timestamp available, include the item (conservative approach)
                filtered_media.append(media)

        console.print(f"[cyan]Found {len(all_media)} total favorites, {len(filtered_media)} match filter[/cyan]")
        media_urls: list[str] = [media.share_url for media in filtered_media]
    else:
        media_urls: list[str] = [media.share_url for media in all_media]

    return _download(ctx, media_urls, try_login=False)


@app.command()
def gui(ctx: typer.Context):
    """Launch the GUI for the application.

    Args:
        ctx (typer.Context): Typer context object.
    """
    from tidal_dl_ng.gui import gui_activate

    ctx.invoke(login, ctx)
    gui_activate(ctx.obj[CTX_TIDAL])


def handle_sigint_term(signum, frame):
    """Set app abort event, so threads can check it and shutdown.

    Args:
        signum: Signal number.
        frame: Current stack frame.
    """
    handling_app: HandlingApp = HandlingApp()

    handling_app.event_abort.set()


if __name__ == "__main__":
    # Catch CTRL+C
    signal.signal(signal.SIGINT, handle_sigint_term)
    signal.signal(signal.SIGTERM, handle_sigint_term)

    # Check if the first argument is a URL. Hacky solution, since Typer does not support positional arguments without options / commands.
    if len(sys.argv) > 1:
        first_arg = sys.argv[1]
        parsed_url = urlparse(first_arg)

        if parsed_url.scheme in ["http", "https"] and parsed_url.netloc:
            # Rewrite sys.argv to simulate `dl <URL>`
            sys.argv.insert(1, "dl")

    app()
