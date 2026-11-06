"""Regression tests for the HTTP/CA dependency stack.

These tests exercise the behaviour that the Dependabot upgrades touch:
``requests``/``urllib3`` retries and streaming, ``requests-cache`` sessions,
``certifi`` TLS verification, and the absence of a Pillow runtime dependency.

They are intentionally self-contained: everything except the opt-in TLS check
runs against a local HTTP server, so the suite stays offline-safe.
"""

from __future__ import annotations

import os
import socket
import ssl
import sys
import threading
from collections.abc import Generator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import certifi
import pytest
import requests
from requests.adapters import HTTPAdapter, Retry

from requests_cache import CachedSession


class _QuietHandler(BaseHTTPRequestHandler):
    """HTTP handler that keeps test output free of request logs."""

    def log_message(self, *_args: Any) -> None:
        """Suppress the default stderr request log."""


class _RetryHandler(_QuietHandler):
    """Return HTTP 500 twice, then a chunked 200 response."""

    def do_GET(self) -> None:  # noqa: N802 - stdlib handler API
        """Serve the canned retry sequence."""
        request_count: int = self.server.request_count  # type: ignore[attr-defined]
        self.server.request_count = request_count + 1  # type: ignore[attr-defined]

        if request_count < 2:
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        body: bytes = b"segment-data-" * 500
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        for offset in range(0, len(body), 512):
            self.wfile.write(body[offset : offset + 512])


class _CountingHandler(_QuietHandler):
    """Return a body that changes on every uncached request."""

    def do_GET(self) -> None:  # noqa: N802 - stdlib handler API
        """Serve a request counter as the response body."""
        request_count: int = self.server.request_count  # type: ignore[attr-defined]
        self.server.request_count = request_count + 1  # type: ignore[attr-defined]

        body: bytes = f"response-{request_count}".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def _serve(handler: type[BaseHTTPRequestHandler]) -> Generator[ThreadingHTTPServer, None, None]:
    """Run an HTTP server on a free local port for the duration of the block.

    Args:
        handler: Request handler class used by the server.

    Yields:
        The running server, with a ``request_count`` attribute set to zero.
    """
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    server.request_count = 0  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _base_url(server: ThreadingHTTPServer) -> str:
    """Return the loopback base URL for a running test server.

    Args:
        server: The running server.

    Returns:
        A URL such as ``http://127.0.0.1:12345``.
    """
    host, port = server.server_address
    return f"http://{host}:{port}"


def test_retry_and_streaming_response() -> None:
    """The default requests/urllib3 retry machinery recovers and streams bodies."""
    retry = Retry(total=5, backoff_factor=0, status_forcelist=[500], allowed_methods={"GET"})
    assert retry.total == 5
    assert "GET" in retry.allowed_methods

    with _serve(_RetryHandler) as server:
        session = requests.Session()
        session.mount("http://", HTTPAdapter(max_retries=retry))
        try:
            response = session.get(f"{_base_url(server)}/segment", stream=True, timeout=5)
            response.raise_for_status()
            content = b"".join(response.iter_content(chunk_size=256))
            response.close()
        finally:
            session.close()

    assert content == b"segment-data-" * 500
    assert server.request_count == 3  # type: ignore[attr-defined]


def test_requests_cache_session_roundtrip(tmp_path: Path) -> None:
    """requests-cache still caches GET responses through SQLite."""
    with _serve(_CountingHandler) as server:
        session = CachedSession(
            cache_name=str(tmp_path / "http_cache"),
            backend="sqlite",
            expire_after=60,
        )
        try:
            first = session.get(f"{_base_url(server)}/item", timeout=5)
            second = session.get(f"{_base_url(server)}/item", timeout=5)
        finally:
            session.close()

    assert first.text == "response-0"
    assert second.text == "response-0"
    assert second.from_cache is True
    assert server.request_count == 1  # type: ignore[attr-defined]
    assert (tmp_path / "http_cache.sqlite").is_file()


def test_no_pillow_runtime_dependency() -> None:
    """The application must not import Pillow at runtime."""
    import web.main  # noqa: F401 - importing is the assertion

    assert "PIL" not in sys.modules

    root = Path(__file__).resolve().parents[1]
    sources = list((root / "engines").rglob("*.py")) + list((root / "web").rglob("*.py"))
    for path in sources:
        text = path.read_text(encoding="utf-8")
        assert "from PIL" not in text, path
        assert "import PIL" not in text, path


@pytest.mark.skipif(os.getenv("RUN_NETWORK_TESTS") != "1", reason="set RUN_NETWORK_TESTS=1 to run")
def test_tidal_tls_verification_with_certifi() -> None:
    """TIDAL endpoints validate against the bundled certifi CA store."""
    context = ssl.create_default_context(cafile=certifi.where())
    with socket.create_connection(("api.tidal.com", 443), timeout=10) as raw_socket:
        with context.wrap_socket(raw_socket, server_hostname="api.tidal.com") as tls_socket:
            certificate = tls_socket.getpeercert()

    assert certificate
    issuer = {key: value for item in certificate["issuer"] for key, value in item}
    assert issuer.get("organizationName") == "Amazon"
