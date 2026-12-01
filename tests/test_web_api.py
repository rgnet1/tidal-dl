"""Integration tests for the Tidal DL Pro web API (auth, search, library, downloads, settings)."""

from __future__ import annotations

import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import FakeEngine


class TestStatusAndIndex:
    """Health, status, and static UI routes."""

    def test_index_returns_html(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, *_ = web_client
        response = client.get("/")
        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]
        assert "Tidal DL Pro" in response.text or "app()" in response.text
        assert "/favicon.svg" in response.text
        assert "/favicon.png" in response.text

    def test_favicon_svg(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, *_ = web_client
        response = client.get("/favicon.svg")
        assert response.status_code == 200
        assert "image/svg+xml" in response.headers["content-type"]
        assert b"<svg" in response.content

    def test_favicon_png(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, *_ = web_client
        response = client.get("/favicon.png")
        assert response.status_code == 200
        assert "image/png" in response.headers["content-type"]
        assert response.content[:8] == b"\x89PNG\r\n\x1a\n"

    def test_favicon_ico(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, *_ = web_client
        response = client.get("/favicon.ico")
        assert response.status_code == 200
        assert response.content[:4] == b"\x00\x00\x01\x00"

    def test_status_unauthenticated(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, main = web_client
        fake_tdlng.authenticated = False
        response = client.get("/api/status")
        assert response.status_code == 200
        body = response.json()
        assert body["authenticated"] is False
        assert body["queued"] == 0
        assert body["engine"] in ("tidal-dl-ng", "tiddl")

    def test_status_authenticated(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, main = web_client
        fake_tdlng.authenticated = True
        main.download_queue.append({"id": "1", "status": "waiting"})
        response = client.get("/api/status")
        body = response.json()
        assert body["authenticated"] is True
        assert body["queued"] == 1


class TestAuthentication:
    """TIDAL OAuth login, finalize, and logout."""

    def test_login_returns_device_url(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = False
        response = client.post("/api/auth/login")
        assert response.status_code == 200
        body = response.json()
        assert body["login_url"] == "https://tidal.com/login/example"
        assert body["expires_in"] == 300

    def test_login_when_already_authenticated(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = True
        response = client.post("/api/auth/login")
        assert response.json() == {"authenticated": True}

    def test_finalize_pending(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, main = web_client
        fake_tdlng.finalize_result = False
        main.pending_auth_engine = "tidal-dl-ng"
        response = client.post("/api/auth/finalize")
        assert response.status_code == 200
        assert response.json() == {"authenticated": False}

    def test_finalize_success(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, main = web_client
        fake_tdlng.finalize_result = True
        main.pending_auth_engine = "tidal-dl-ng"
        response = client.post("/api/auth/finalize")
        assert response.json() == {"authenticated": True}
        assert fake_tdlng.authenticated is True
        assert main.pending_auth_engine is None

    def test_logout_clears_session(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = True
        fake_tdlng.tidal.session.check_login.return_value = True
        response = client.post("/api/auth/logout")
        assert response.status_code == 200
        assert response.json() == {"ok": True}


class TestSearch:
    """Search requires authentication and returns engine results."""

    def test_search_requires_auth(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = False
        response = client.post("/api/search", json={"query": "test track", "media_type": "Track"})
        assert response.status_code == 401

    def test_search_returns_results(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = True
        fake_tdlng.search_response = {
            "results": [
                {
                    "id": "123",
                    "title": "Example Track",
                    "type": "Track",
                    "artist": "Example Artist",
                }
            ]
        }
        response = client.post("/api/search", json={"query": "example", "media_type": "Track"})
        assert response.status_code == 200
        body = response.json()
        assert len(body["results"]) == 1
        assert body["results"][0]["title"] == "Example Track"


class TestLibrary:
    """User library lists and item browsing."""

    def test_library_lists_requires_auth(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = False
        response = client.get("/api/library/lists")
        assert response.status_code == 401

    def test_library_lists_success(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = True
        fake_tdlng.library_lists_response = {
            "playlists": [{"id": "pl-1", "title": "My Playlist"}],
            "mixes": [],
            "favorites": [{"id": "fav_tracks", "title": "Favorite Tracks"}],
        }
        response = client.get("/api/library/lists")
        assert response.status_code == 200
        body = response.json()
        assert body["playlists"][0]["title"] == "My Playlist"
        assert body["favorites"][0]["id"] == "fav_tracks"

    def test_library_items_success(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = True
        fake_tdlng.library_items_response = {"items": [{"id": "t-1", "title": "Song One", "type": "Track"}]}
        response = client.get("/api/library/items/pl-1")
        assert response.status_code == 200
        assert response.json()["items"][0]["title"] == "Song One"

    def test_library_items_not_found(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = True
        response = client.get("/api/library/items/missing")
        assert response.status_code == 404

    def test_library_items_bad_request(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = True
        response = client.get("/api/library/items/bad")
        assert response.status_code == 400


class TestDownloadQueue:
    """Add items to queue, start processing, and clear."""

    def test_download_add_requires_auth(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = False
        response = client.post(
            "/api/download/add",
            json={"media_id": "123", "media_type": "Track"},
        )
        assert response.status_code == 401

    def test_download_add_single_item(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, main = web_client
        fake_tdlng.authenticated = True
        fake_tdlng.resolve_map = {
            "123": {"id": "123", "title": "Track One", "type": "Track"},
        }
        response = client.post(
            "/api/download/add",
            json={"media_id": "123", "media_type": "Track"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["added"] == 1
        assert body["queue_size"] == 1
        assert main.download_queue[0]["status"] == "waiting"
        assert main.download_queue[0]["title"] == "Track One"

    def test_download_add_multiple_comma_separated(
        self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]
    ) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = True
        fake_tdlng.resolve_map = {
            "1": {"id": "1", "title": "A", "type": "Track"},
            "2": {"id": "2", "title": "B", "type": "Track"},
        }
        response = client.post(
            "/api/download/add",
            json={"media_id": "1, 2", "media_type": "Track"},
        )
        body = response.json()
        assert body["added"] == 2
        assert body["queue_size"] == 2

    def test_download_add_unknown_engine(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = True
        response = client.post(
            "/api/download/add",
            json={"media_id": "1", "media_type": "Track", "engine": "unknown"},
        )
        assert response.status_code == 400

    def test_download_url_queues_and_starts(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = True
        fake_tdlng.resolve_map = {"77": {"id": "77", "title": "Some Album", "type": "Album"}}
        response = client.post("/api/download/url", json={"url": "https://tidal.com/browse/album/77/u"})
        assert response.status_code == 200
        assert response.json() == {
            "media_type": "album",
            "media_id": "77",
            "title": "Some Album",
            "lyrics_only": False,
            "queue_size": 1,
        }

        deadline = time.time() + 5.0
        while time.time() < deadline and not fake_tdlng.download_calls:
            time.sleep(0.05)
        assert fake_tdlng.download_calls[0]["title"] == "Some Album"

    def test_download_url_lyrics_only_uses_lyrics_writer(
        self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]
    ) -> None:
        client, fake_tdlng, _, main = web_client
        fake_tdlng.authenticated = True
        fake_tdlng.resolve_map = {"5": {"id": "5", "title": "Song", "type": "Track"}}
        response = client.post("/api/download/url", json={"url": "https://tidal.com/track/5", "lyrics_only": True})
        assert response.status_code == 200
        assert response.json()["lyrics_only"] is True

        deadline = time.time() + 5.0
        while time.time() < deadline and main.download_queue[0]["status"] != "finished":
            time.sleep(0.05)
        assert [e["title"] for e in fake_tdlng.lyrics_calls] == ["Song"]
        assert fake_tdlng.download_calls == []
        assert main.download_queue[0]["lyrics_summary"] == "lyrics saved for 1 of 1 track"

    def test_lyrics_only_setting_is_default_and_request_can_override(
        self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]
    ) -> None:
        client, fake_tdlng, _, main = web_client
        fake_tdlng.authenticated = True
        fake_tdlng.resolve_map = {"5": {"id": "5", "title": "Song", "type": "Track"}}
        assert client.patch("/api/settings", json={"lyrics_only": True}).json()["lyrics_only"] is True

        client.post("/api/download/add", json={"media_id": "5", "media_type": "track"})
        client.post("/api/download/add", json={"media_id": "5", "media_type": "track", "lyrics_only": False})
        assert [e["lyrics_only"] for e in main.download_queue] == [True, False]

    def test_lyrics_only_and_audio_of_same_id_both_run(
        self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]
    ) -> None:
        client, fake_tdlng, _, main = web_client
        fake_tdlng.authenticated = True
        fake_tdlng.resolve_map = {"5": {"id": "5", "title": "Song", "type": "Track"}}
        client.post("/api/download/add", json={"media_id": "5", "media_type": "track", "lyrics_only": True})
        client.post("/api/download/add", json={"media_id": "5", "media_type": "track"})
        client.post("/api/download/start")

        deadline = time.time() + 5.0
        while time.time() < deadline and not (fake_tdlng.lyrics_calls and fake_tdlng.download_calls):
            time.sleep(0.05)
        assert len(fake_tdlng.lyrics_calls) == 1
        assert len(fake_tdlng.download_calls) == 1

    def test_download_url_rejects_non_tidal_url(
        self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]
    ) -> None:
        client, fake_tdlng, _, main = web_client
        fake_tdlng.authenticated = True
        response = client.post("/api/download/url", json={"url": "https://example.com/track/1"})
        assert response.status_code == 400
        assert main.download_queue == []

    def test_download_url_unknown_media(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = True
        response = client.post("/api/download/url", json={"url": "https://listen.tidal.com/track/999"})
        assert response.status_code == 404

    def test_download_url_requires_auth(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = False
        response = client.post("/api/download/url", json={"url": "https://tidal.com/track/1"})
        assert response.status_code == 401

    def test_download_queue_get_and_clear(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, main = web_client
        fake_tdlng.authenticated = True
        fake_tdlng.resolve_map = {"9": {"id": "9", "title": "Queued", "type": "Track"}}
        client.post("/api/download/add", json={"media_id": "9", "media_type": "Track"})
        get_resp = client.get("/api/download/queue")
        assert len(get_resp.json()["queue"]) == 1
        clear_resp = client.delete("/api/download/queue")
        assert clear_resp.json() == {"ok": True}
        assert client.get("/api/download/queue").json()["queue"] == []

    def test_download_start_empty_queue(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, *_ = web_client
        response = client.post("/api/download/start")
        assert response.status_code == 200
        assert response.json()["message"] == "Queue is empty"

    def test_download_start_processes_queue(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = True
        fake_tdlng.resolve_map = {
            "42": {"id": "42", "title": "Download Me", "type": "Track"},
        }
        client.post("/api/download/add", json={"media_id": "42", "media_type": "Track"})
        response = client.post("/api/download/start")
        assert response.status_code == 200
        assert response.json()["message"] == "Processing started"

        deadline = time.time() + 5.0
        final_status = "waiting"
        while time.time() < deadline:
            queue = client.get("/api/download/queue").json()["queue"]
            if queue and queue[0]["status"] in ("done", "failed", "downloading"):
                final_status = queue[0]["status"]
            if final_status == "done":
                break
            time.sleep(0.05)

        assert final_status == "done"
        assert len(fake_tdlng.download_calls) == 1
        assert fake_tdlng.download_calls[0]["title"] == "Download Me"

    def test_repeat_queue_downloads_once(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, fake_tdlng, _, _ = web_client
        fake_tdlng.authenticated = True
        fake_tdlng.resolve_map = {
            "42": {"id": "42", "title": "Download Me", "type": "Track"},
        }
        client.post("/api/download/add", json={"media_id": "42", "media_type": "Track"})
        client.post("/api/download/start")

        deadline = time.time() + 5.0
        while time.time() < deadline and len(fake_tdlng.download_calls) < 1:
            time.sleep(0.05)
        assert len(fake_tdlng.download_calls) == 1

        client.post("/api/download/add", json={"media_id": "42", "media_type": "Track"})
        client.post("/api/download/start")
        deadline = time.time() + 5.0
        skipped = ""
        while time.time() < deadline:
            queue = client.get("/api/download/queue").json()["queue"]
            if len(queue) >= 2 and queue[-1]["status"] == "finished":
                skipped = queue[-1]["status"]
                break
            time.sleep(0.05)
        assert skipped == "finished"
        assert len(fake_tdlng.download_calls) == 1


class TestSettings:
    """Read and update unified download settings."""

    def test_settings_get_defaults(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, *_ = web_client
        response = client.get("/api/settings")
        assert response.status_code == 200
        body = response.json()
        assert "download_base_path" in body
        assert "quality_audio" in body
        assert body["active_engine"] in ("tidal-dl-ng", "tiddl")

    def test_settings_put_valid(
        self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any], settings_payload: dict
    ) -> None:
        client, *_ = web_client
        response = client.put("/api/settings", json=settings_payload)
        assert response.status_code == 200
        assert response.json() == {"saved": True}

        saved = client.get("/api/settings").json()
        assert saved["quality_audio"] == "LOSSLESS"
        assert saved["quality_video"] == "720"
        assert saved["downloads_concurrent_max"] == 2
        assert saved["active_engine"] == "tidal-dl-ng"

    def test_settings_put_invalid_audio_quality(
        self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any], settings_payload: dict
    ) -> None:
        client, *_ = web_client
        settings_payload["quality_audio"] = "NOT_A_REAL_QUALITY"
        response = client.put("/api/settings", json=settings_payload)
        assert response.status_code == 400

    def test_settings_patch_changes_only_given_key(
        self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any], settings_payload: dict
    ) -> None:
        client, *_ = web_client
        client.put("/api/settings", json=settings_payload)
        before = client.get("/api/settings").json()

        response = client.patch("/api/settings", json={"quality_audio": "HIGH"})
        assert response.status_code == 200
        after = response.json()
        assert after["quality_audio"] == "HIGH"
        assert {k: v for k, v in after.items() if k != "quality_audio"} == {
            k: v for k, v in before.items() if k != "quality_audio"
        }
        assert client.get("/api/settings").json() == after

    def test_settings_patch_converts_text_values(
        self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]
    ) -> None:
        client, *_ = web_client
        response = client.patch(
            "/api/settings",
            json={"skip_existing": "false", "downloads_concurrent_max": "9", "quality_video": "1080"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["skip_existing"] is False
        assert body["downloads_concurrent_max"] == 5  # clamped to 1..5
        assert body["quality_video"] == "1080"

    @pytest.mark.parametrize(
        ("patch_body", "status"),
        [
            ({}, 400),
            ({"quality_audio": "NOPE"}, 400),
            ({"active_engine": "other"}, 400),
            ({"not_a_setting": 1}, 422),
            ({"skip_existing": "maybe"}, 422),
        ],
    )
    def test_settings_patch_rejects_bad_input(
        self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any], patch_body: dict, status: int
    ) -> None:
        client, *_ = web_client
        before = client.get("/api/settings").json()
        response = client.patch("/api/settings", json=patch_body)
        assert response.status_code == status
        assert client.get("/api/settings").json() == before


class TestActivityLogs:
    """Buffered download/TIDAL messages for the web UI log panel."""

    def test_logs_list_and_clear(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        from web import event_log

        client, *_ = web_client
        event_log.clear()
        event_log.append("info", "Test log line", source="test")
        response = client.get("/api/logs")
        assert response.status_code == 200
        logs = response.json()["logs"]
        assert any(row["message"] == "Test log line" for row in logs)

        clear = client.delete("/api/logs")
        assert clear.status_code == 200
        assert clear.json() == {"ok": True}
        assert client.get("/api/logs").json()["logs"] == []


class TestWebSocket:
    """Real-time download progress channel."""

    def test_websocket_accepts_connection(self, web_client: tuple[TestClient, FakeEngine, FakeEngine, Any]) -> None:
        client, *_ = web_client
        with client.websocket_connect("/ws") as ws:
            ws.send_text("ping")
