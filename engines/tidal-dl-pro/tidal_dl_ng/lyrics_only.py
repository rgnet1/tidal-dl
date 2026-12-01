"""Save only the ``.lrc`` lyrics files for TIDAL media, without downloading audio.

Each lyrics file goes where the audio file would go under the same path template, with an ``.lrc``
extension, so it lines up with audio downloaded before or later. Tracks without lyrics on TIDAL are
skipped. Synced lyrics are preferred; plain-text lyrics are used when a track has no synced version.
"""

import pathlib
from collections.abc import Callable
from concurrent import futures
from dataclasses import dataclass, field
from enum import StrEnum
from logging import Logger

import requests
from tidalapi import Album, Artist, Mix, Playlist, Session, Track, UserPlaylist
from tidalapi.exceptions import MetadataNotAvailable, TidalAPIError

from tidal_dl_ng.config import Settings
from tidal_dl_ng.constants import EXTENSION_LYRICS
from tidal_dl_ng.helper.path import format_path_media, get_format_template, path_file_sanitize
from tidal_dl_ng.helper.tidal import items_results_all, name_builder_item

# Downloads in this app always end as FLAC; the extension is replaced by .lrc, so this only
# keeps path sanitizing (length limits) identical to the audio file's.
EXTENSION_AUDIO_PLACEHOLDER: str = ".flac"


class LyricsStatus(StrEnum):
    """Outcome for one track."""

    SAVED = "saved"
    EXISTS = "exists"
    MISSING = "missing"
    FAILED = "failed"


@dataclass
class LyricsResult:
    """Counts for one lyrics-only job."""

    saved: int = 0
    exists: int = 0
    missing: int = 0
    failed: int = 0
    paths: list[pathlib.Path] = field(default_factory=list)

    @property
    def total(self) -> int:
        """Return the number of tracks looked at.

        Returns:
            int: Sum of all outcomes.
        """
        return self.saved + self.exists + self.missing + self.failed

    def summary(self) -> str:
        """Return a one-line summary such as ``lyrics saved for 9 of 12 tracks (3 without lyrics)``.

        Returns:
            str: Summary text.
        """
        text = f"lyrics saved for {self.saved} of {self.total} track{'s' if self.total != 1 else ''}"
        extra = []
        if self.exists:
            extra.append(f"{self.exists} already saved")
        if self.missing:
            extra.append(f"{self.missing} without lyrics")
        if self.failed:
            extra.append(f"{self.failed} failed")

        return f"{text} ({', '.join(extra)})" if extra else text


def lyrics_text(track: Track) -> str | None:
    """Return a track's lyrics, synced when TIDAL has them.

    Args:
        track (Track): TIDAL track.

    Returns:
        str | None: LRC-timed lyrics, else plain lyrics, else None when the track has none.
    """
    lyrics = track.lyrics()

    return (lyrics.subtitles or lyrics.text or "").strip() or None


class LyricsOnlyDownload:
    """Write ``.lrc`` files for tracks, albums, playlists, mixes and artists."""

    def __init__(
        self,
        session: Session,
        settings: Settings,
        fn_logger: Logger,
        skip_existing: bool = True,
        abort: Callable[[], bool] | None = None,
        on_track_done: Callable[[int, int], None] | None = None,
    ) -> None:
        """Set up the job.

        Args:
            session (Session): Logged-in TIDAL session.
            settings (Settings): tidal-dl-ng settings (base path, templates, name options).
            fn_logger (Logger): Logger.
            skip_existing (bool, optional): Keep an ``.lrc`` that already exists. Defaults to True.
            abort (Callable[[], bool] | None, optional): Returns True to stop early. Defaults to None.
            on_track_done (Callable[[int, int], None] | None, optional): Called with (done, total) after
                each track. Defaults to None.
        """
        self.session = session
        self.settings = settings
        self.fn_logger = fn_logger
        self.skip_existing = skip_existing
        self._abort = abort or (lambda: False)
        self._on_track_done = on_track_done

    def path_lyrics(
        self, track: Track, file_template: str, list_position: int = 0, list_total: int = 0
    ) -> pathlib.Path:
        """Return where the track's ``.lrc`` file goes: the audio file's path with ``.lrc``.

        Args:
            track (Track): TIDAL track.
            file_template (str): Path template, as used for the audio file.
            list_position (int, optional): Position in its album or list. Defaults to 0.
            list_total (int, optional): Items in its album or list. Defaults to 0.

        Returns:
            pathlib.Path: Absolute ``.lrc`` path.
        """
        data = self.settings.data
        file_name_relative = format_path_media(
            file_template,
            track,
            data.album_track_num_pad_min,
            list_position,
            list_total,
            delimiter_artist=data.filename_delimiter_artist,
            delimiter_album_artist=data.filename_delimiter_album_artist,
            use_primary_album_artist=data.use_primary_album_artist,
        )
        path_audio = (
            pathlib.Path(data.download_base_path).expanduser() / (file_name_relative + EXTENSION_AUDIO_PLACEHOLDER)
        ).absolute()
        path_audio = pathlib.Path(path_file_sanitize(path_audio, adapt=True))

        return path_audio.with_suffix(EXTENSION_LYRICS)

    def track(
        self, track: Track, file_template: str, list_position: int = 0, list_total: int = 0
    ) -> tuple[LyricsStatus, pathlib.Path | None]:
        """Save one track's lyrics.

        Args:
            track (Track): TIDAL track.
            file_template (str): Path template.
            list_position (int, optional): Position in its album or list. Defaults to 0.
            list_total (int, optional): Items in its album or list. Defaults to 0.

        Returns:
            tuple[LyricsStatus, pathlib.Path | None]: What happened, and the ``.lrc`` path when it was saved.
        """
        name = name_builder_item(track)
        try:
            # Album details (album artist, release date) fill the path template, as for audio.
            if getattr(track, "album", None) is None or list_total:
                track = self.session.track(str(track.id), with_album=True)

            path_lrc = self.path_lyrics(track, file_template, list_position, list_total)
            if self.skip_existing and path_lrc.is_file():
                self.fn_logger.debug(f"Lyrics already saved: '{path_lrc}'")

                return LyricsStatus.EXISTS, None

            text = lyrics_text(track)
        except MetadataNotAvailable:
            text = None
        except (TidalAPIError, requests.RequestException) as e:
            self.fn_logger.warning(f"Could not get lyrics for `{name}`: {e}")

            return LyricsStatus.FAILED, None

        if not text:
            self.fn_logger.info(f"No lyrics on TIDAL for `{name}`.")

            return LyricsStatus.MISSING, None

        try:
            path_lrc.parent.mkdir(parents=True, exist_ok=True)
            path_lrc.write_text(text + "\n", encoding="utf-8")
        except OSError:
            self.fn_logger.exception(f"Could not write lyrics for `{name}` to '{path_lrc}'")

            return LyricsStatus.FAILED, None

        self.fn_logger.info(f"Saved lyrics: '{path_lrc}'")

        return LyricsStatus.SAVED, path_lrc

    def _jobs(self, media: Track | Album | Playlist | UserPlaylist | Mix | Artist) -> list[tuple[Track, str, int, int]]:
        """List the tracks to handle with their path template and list position.

        Args:
            media (Track | Album | Playlist | UserPlaylist | Mix | Artist): What to save lyrics for.

        Returns:
            list[tuple[Track, str, int, int]]: (track, template, position, total) per track.

        Raises:
            ValueError: For media without tracks, such as a video.
        """
        if isinstance(media, Track):
            return [(media, get_format_template(media, self.settings), 0, 0)]

        if isinstance(media, Artist):
            jobs: list[tuple[Track, str, int, int]] = []
            for album in items_results_all(media):
                if isinstance(album, Album):
                    jobs.extend(self._jobs(album))

            return jobs

        if not isinstance(media, Album | Playlist | UserPlaylist | Mix):
            # An unsupported item (e.g. a video), not a wrong argument type.
            raise ValueError(f"No lyrics for {type(media).__name__.lower()} items")  # noqa: TRY004

        data = self.settings.data
        list_template = format_path_media(
            get_format_template(media, self.settings),
            media,
            delimiter_artist=data.filename_delimiter_artist,
            delimiter_album_artist=data.filename_delimiter_album_artist,
            use_primary_album_artist=data.use_primary_album_artist,
        )
        tracks = [item for item in items_results_all(media, videos_include=False) if isinstance(item, Track)]

        return [(track, list_template, position, len(tracks)) for position, track in enumerate(tracks, start=1)]

    def download(self, media: Track | Album | Playlist | UserPlaylist | Mix | Artist) -> LyricsResult:
        """Save lyrics for every track in ``media``.

        Args:
            media (Track | Album | Playlist | UserPlaylist | Mix | Artist): What to save lyrics for.

        Returns:
            LyricsResult: Counts and saved paths.

        Raises:
            ValueError: For media without tracks, such as a video.
        """
        jobs = self._jobs(media)
        result = LyricsResult()
        workers = max(1, int(self.settings.data.downloads_concurrent_max or 1))

        with futures.ThreadPoolExecutor(max_workers=workers, thread_name_prefix="lyrics") as executor:
            pending = [executor.submit(self._run_one, *job) for job in jobs]
            for done, future in enumerate(futures.as_completed(pending), start=1):
                status, path_lrc = future.result()
                setattr(result, status.value, getattr(result, status.value) + 1)
                if path_lrc is not None:
                    result.paths.append(path_lrc)
                if self._on_track_done is not None:
                    self._on_track_done(done, len(jobs))

        return result

    def _run_one(
        self, track: Track, file_template: str, list_position: int, list_total: int
    ) -> tuple[LyricsStatus, pathlib.Path | None]:
        """Save one track unless the job was stopped.

        Args:
            track (Track): TIDAL track.
            file_template (str): Path template.
            list_position (int): Position in its list.
            list_total (int): Items in its list.

        Returns:
            tuple[LyricsStatus, pathlib.Path | None]: As ``track``; FAILED when stopped before starting.
        """
        if self._abort():
            return LyricsStatus.FAILED, None

        return self.track(track, file_template, list_position, list_total)
