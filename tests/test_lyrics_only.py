"""Tests for lyrics-only downloads: ``.lrc`` files saved where the audio would go, no audio fetched."""

import logging
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from tidalapi import Album, Track, Video
from tidalapi.exceptions import MetadataNotAvailable, TooManyRequests

from tidal_dl_ng import lyrics_only
from tidal_dl_ng.lyrics_only import LyricsOnlyDownload, LyricsStatus

LOGGER = logging.getLogger("test.lyrics_only")


def _settings(base: Path, concurrent: int = 2) -> SimpleNamespace:
    """Minimal tidal-dl-ng settings with the fields the lyrics writer reads."""
    return SimpleNamespace(
        data=SimpleNamespace(
            download_base_path=str(base),
            format_track="Tracks/{artist_name} - {track_title}",
            format_album="Albums/{album_title}/{album_track_num}. {track_title}",
            format_playlist="Playlists/{playlist_name}/{list_pos}. {track_title}",
            format_mix="Mix/{mix_name}/{track_title}",
            format_video="Videos/{track_title}",
            album_track_num_pad_min=2,
            filename_delimiter_artist=", ",
            filename_delimiter_album_artist=", ",
            use_primary_album_artist=False,
            downloads_concurrent_max=concurrent,
        )
    )


def _track(track_id: int, title: str, synced: str = "", text: str = "", error: Exception | None = None) -> MagicMock:
    """A fake ``tidalapi.Track`` with lyrics."""
    track = MagicMock(spec=Track)
    track.id = track_id
    track.name = title
    track.album = SimpleNamespace(name="Album")
    if error is not None:
        track.lyrics.side_effect = error
    else:
        track.lyrics.return_value = SimpleNamespace(subtitles=synced, text=text)
    return track


def _fake_format(template: str, media: Any, _pad: int = 0, list_pos: int = 0, _total: int = 0, **_kwargs: Any) -> str:
    """Stand-in for ``format_path_media``: like the real one, a list fills only its own tokens."""
    name = str(getattr(media, "name", ""))
    if not isinstance(media, Track):
        return template.replace("{album_title}", name)
    return (
        template.replace("{artist_name}", "Artist")
        .replace("{track_title}", name)
        .replace("{album_track_num}", f"{list_pos:02d}")
    )


@pytest.fixture(autouse=True)
def fake_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the simple template filler and keep sanitizing as a no-op."""
    monkeypatch.setattr(lyrics_only, "format_path_media", _fake_format)
    monkeypatch.setattr(lyrics_only, "path_file_sanitize", lambda path, adapt=False: path)
    monkeypatch.setattr(lyrics_only, "name_builder_item", lambda media: str(media.name))


def _session(tracks: dict[int, MagicMock]) -> MagicMock:
    session = MagicMock()
    session.track.side_effect = lambda track_id, with_album=True: tracks[int(track_id)]
    return session


def test_single_track_saves_synced_lyrics_next_to_audio_path(tmp_path: Path) -> None:
    track = _track(1, "Song", synced="[00:01.00]Hello", text="Hello")
    job = LyricsOnlyDownload(_session({1: track}), _settings(tmp_path), LOGGER)

    result = job.download(track)

    path = tmp_path / "Tracks" / "Artist - Song.lrc"
    assert result.saved == 1
    assert result.paths == [path]
    assert path.read_text(encoding="utf-8") == "[00:01.00]Hello\n"


def test_plain_lyrics_used_when_not_synced(tmp_path: Path) -> None:
    track = _track(1, "Song", text="Just words")
    LyricsOnlyDownload(_session({1: track}), _settings(tmp_path), LOGGER).download(track)

    assert (tmp_path / "Tracks" / "Artist - Song.lrc").read_text(encoding="utf-8") == "Just words\n"


@pytest.mark.parametrize(
    ("track_kwargs", "status"),
    [
        ({"error": MetadataNotAvailable("none")}, LyricsStatus.MISSING),
        ({"synced": "", "text": "  "}, LyricsStatus.MISSING),
        ({"error": TooManyRequests("slow down")}, LyricsStatus.FAILED),
    ],
)
def test_track_without_lyrics_writes_nothing(
    tmp_path: Path, track_kwargs: dict[str, Any], status: LyricsStatus
) -> None:
    track = _track(1, "Song", **track_kwargs)
    job = LyricsOnlyDownload(_session({1: track}), _settings(tmp_path), LOGGER)

    assert job.track(track, "Tracks/{artist_name} - {track_title}") == (status, None)
    assert not any(tmp_path.rglob("*.lrc"))


def test_existing_lrc_is_kept_when_skip_existing(tmp_path: Path) -> None:
    path = tmp_path / "Tracks" / "Artist - Song.lrc"
    path.parent.mkdir(parents=True)
    path.write_text("old\n")
    track = _track(1, "Song", synced="[00:01.00]new")

    result = LyricsOnlyDownload(_session({1: track}), _settings(tmp_path), LOGGER).download(track)
    assert (result.exists, result.saved) == (1, 0)
    assert path.read_text() == "old\n"
    track.lyrics.assert_not_called()

    result = LyricsOnlyDownload(_session({1: track}), _settings(tmp_path), LOGGER, skip_existing=False).download(track)
    assert result.saved == 1
    assert path.read_text() == "[00:01.00]new\n"


def test_album_saves_each_track_with_position_and_counts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tracks = {
        1: _track(1, "One", synced="[00:01.00]one"),
        2: _track(2, "Two", error=MetadataNotAvailable("none")),
        3: _track(3, "Three", text="three"),
    }
    album = MagicMock(spec=Album)
    album.name = "Record"
    video = MagicMock(spec=Video)
    monkeypatch.setattr(lyrics_only, "items_results_all", lambda media, videos_include=True: [*tracks.values(), video])
    progress: list[tuple[int, int]] = []

    result = LyricsOnlyDownload(
        _session(tracks), _settings(tmp_path), LOGGER, on_track_done=lambda d, t: progress.append((d, t))
    ).download(album)

    assert (result.saved, result.missing, result.total) == (2, 1, 3)
    assert result.summary() == "lyrics saved for 2 of 3 tracks (1 without lyrics)"
    folder = tmp_path / "Albums" / "Record"
    assert sorted(p.name for p in folder.iterdir()) == ["01. One.lrc", "03. Three.lrc"]
    assert sorted(progress) == [(1, 3), (2, 3), (3, 3)]


def test_video_has_no_lyrics(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="No lyrics for"):
        LyricsOnlyDownload(MagicMock(), _settings(tmp_path), LOGGER).download(MagicMock(spec=Video))


def test_abort_stops_remaining_tracks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tracks = {i: _track(i, f"T{i}", synced="x") for i in range(1, 5)}
    album = MagicMock(spec=Album)
    album.name = "Record"
    monkeypatch.setattr(lyrics_only, "items_results_all", lambda media, videos_include=True: list(tracks.values()))
    stop = threading.Event()
    stop.set()

    result = LyricsOnlyDownload(_session(tracks), _settings(tmp_path, 1), LOGGER, abort=stop.is_set).download(album)

    assert (result.saved, result.failed) == (0, 4)
    assert not any(tmp_path.rglob("*.lrc"))
