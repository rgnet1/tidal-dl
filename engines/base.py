from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any


class Engine(ABC):
    """Pluggable TIDAL backend.

    Implementations live in ``engines/<name>/`` (``tidal-dl-pro``, ``tidal-dl``).
    """

    name: str
    on_token_refresh: Callable[[dict[str, Any]], None] | None = None

    @abstractmethod
    def is_authenticated(self) -> bool: ...

    @abstractmethod
    def start_login(self) -> dict[str, Any]:
        """Return {authenticated?, login_url?, expires_in?}."""

    @abstractmethod
    def finalize_login(self) -> bool: ...

    @abstractmethod
    def logout(self) -> None: ...

    @abstractmethod
    def library_lists(self) -> dict[str, Any]: ...

    @abstractmethod
    def library_items(self, list_id: str) -> dict[str, Any]: ...

    @abstractmethod
    def search(self, query: str, media_type: str) -> dict[str, Any]: ...

    @abstractmethod
    def resolve_media(self, media_id: str, media_type: str) -> dict[str, Any] | None:
        """Return a queue-ready dict {id,title,type} or None."""

    @abstractmethod
    def download_entry(self, entry: dict[str, Any], abort: Callable[[], bool]) -> None:
        """Mutate entry status/progress/error and emit websocket events via inject."""

    def download_lyrics_entry(self, entry: dict[str, Any], abort: Callable[[], bool]) -> None:
        """Save only the ``.lrc`` lyrics files for a queue entry.

        Engines without a lyrics writer mark the entry failed.

        Args:
            entry (dict[str, Any]): Queue entry; status, progress and error are updated in place.
            abort (Callable[[], bool]): Returns True when the queue was stopped.
        """
        del abort
        entry["status"] = "failed"
        entry["progress"] = -1
        entry["error"] = f"Lyrics-only downloads are not supported by the {self.name} engine"
