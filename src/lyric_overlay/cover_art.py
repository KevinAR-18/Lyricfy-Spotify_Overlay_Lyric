from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from .memory_cache import ByteCache
from .models import TrackInfo

if TYPE_CHECKING:
    import requests


MAX_COVER_BYTES = 8 * 1024 * 1024
COVER_TIMEOUT_SECONDS = 5


def _is_supported_image_bytes(data: bytes) -> bool:
    if len(data) < 4:
        return False
    return (
        data.startswith(b"\x89PNG\r\n\x1a\n")
        or data.startswith(b"\xff\xd8\xff")
        or data.startswith((b"GIF87a", b"GIF89a"))
        or data.startswith(b"BM")
        or (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP")
        or data.startswith((b"\x00\x00\x01\x00", b"II*\x00", b"MM\x00*"))
    )


class CoverArtRepository:
    def __init__(self, max_entries: int = 8, max_bytes: int = 8 * 1024 * 1024) -> None:
        self.max_entries = max(1, max_entries)
        self._cache = ByteCache(self.max_entries, max_bytes)
        self._lock = threading.Lock()
        self._session_instance: requests.Session | None = None

    @property
    def _session(self) -> requests.Session:
        with self._lock:
            if self._session_instance is None:
                import requests

                session = requests.Session()
                session.headers.update({"User-Agent": "Lyricfy/1.4"})
                self._session_instance = session
            return self._session_instance

    def get_cover(self, track: TrackInfo) -> bytes | None:
        # Windows media thumbnails are already cached in WindowsMediaSpotifyClient;
        # avoid storing a second 8 MiB copy of the same bytes here.
        if track.cover_data:
            return track.cover_data

        key = track.track_id
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                return cached

        data = self._download_cover(track.cover_url)
        if data is not None:
            with self._lock:
                self._cache[key] = data
        return data

    def close(self) -> None:
        with self._lock:
            self._cache.clear()
            session = self._session_instance
            self._session_instance = None
        if session is not None:
            session.close()

    def _download_cover(self, url: str | None) -> bytes | None:
        if not url:
            return None
        import requests

        response = None
        try:
            response = self._session.get(url, timeout=COVER_TIMEOUT_SECONDS, stream=True)
            response.raise_for_status()
            content_length = int(response.headers.get("Content-Length") or 0)
            if content_length > MAX_COVER_BYTES:
                return None
            parts: list[bytes] = []
            size = 0
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                size += len(chunk)
                if size > MAX_COVER_BYTES:
                    return None
                parts.append(chunk)
            content = b"".join(parts)
        except (requests.RequestException, ValueError):
            return None
        finally:
            if response is not None:
                response.close()
        if not content or len(content) > MAX_COVER_BYTES or not _is_supported_image_bytes(content):
            return None
        return content
