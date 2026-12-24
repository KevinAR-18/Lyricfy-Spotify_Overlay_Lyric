from __future__ import annotations

import asyncio
import hashlib
import math
import time
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Protocol

from .config import SPOTIFY_API_PLAYBACK_SOURCE, TOKEN_CACHE, WINDOWS_PLAYBACK_SOURCE
from .memory_cache import ByteCache
from .models import TrackInfo


SPOTIFY_SCOPES = "user-read-currently-playing user-read-playback-state"
RATE_LIMIT_COOLDOWN_SECONDS = 60
# Largest size either presentation renders album artwork at.
MIN_COVER_WIDTH_PX = 104

# Windows media session can occasionally reject a COM/WinRT call after running for
# a long time. Treat it as a transient miss instead of showing raw HRESULT text.
WINDOWS_MEDIA_TRANSIENT_WINERRORS = {-2147418110, -214741810}
MAX_WINDOWS_COVER_BYTES = 8 * 1024 * 1024


class TransientPlaybackError(RuntimeError):
    """Temporary media-session timeout or COM hiccup; caller should keep last state."""


def stable_windows_track_id(source_app: str, artist: str, title: str, duration_ms: int) -> str:
    normalized_artist = " ".join(artist.casefold().split())
    normalized_title = " ".join(title.casefold().split())
    duration_seconds = round(duration_ms / 1000) if duration_ms > 0 else 0
    return f"{source_app}:{normalized_artist}:{normalized_title}:{duration_seconds}"


def pick_cover_url(images: list[dict[str, Any]]) -> str | None:
    """Return the smallest cover that is still sharp, or the first one if sizes are unknown."""
    large_enough = [image for image in images if (image.get("width") or 0) >= MIN_COVER_WIDTH_PX]
    if large_enough:
        return min(large_enough, key=lambda image: image["width"])["url"]
    return images[0]["url"] if images else None


def retry_after_seconds(headers) -> int:
    try:
        seconds = int((headers or {}).get("Retry-After"))
    except (TypeError, ValueError):
        return RATE_LIMIT_COOLDOWN_SECONDS
    return max(1, seconds)


class PlaybackClient(Protocol):
    def get_current_track(self) -> TrackInfo | None:
        ...


class WindowsMediaSpotifyClient:
    _data_reader_class = None
    _COVER_RETRY_DELAYS = (0.5, 1.0, 2.0, 5.0)
    _COVER_VERIFY_DELAY_SECONDS = 1.2
    _COVER_VERIFY_CHECKS = 2
    _THUMBNAIL_READ_TIMEOUT_SECONDS = 1.0
    _DURATION_JITTER_MS = 2000

    def __init__(self) -> None:
        try:
            from winsdk.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus,
            )
        except ImportError as exc:
            raise RuntimeError(
                "Windows media session support is not installed. Install the `winsdk` package."
            ) from exc

        self._manager_class = GlobalSystemMediaTransportControlsSessionManager
        self._playback_status = GlobalSystemMediaTransportControlsSessionPlaybackStatus
        self._cover_cache = ByteCache()
        self._cover_retry_at: OrderedDict[str, float] = OrderedDict()
        self._cover_retry_count: OrderedDict[str, int] = OrderedDict()
        self._artwork_enabled = True
        self._loop: asyncio.AbstractEventLoop | None = None
        self._manager = None
        self._manager_key: tuple[object, int] | None = None
        self._last_track_identity: tuple[str, str, str] | None = None
        self._last_track_duration_ms: int = 0
        self._last_cover_track_id: str | None = None
        self._last_cover_album: str = ""
        self._last_cover_digest: bytes | None = None
        self._pending_cover: tuple[str, bytes, bytes, float, int] | None = None

    def set_artwork_enabled(self, enabled: bool) -> None:
        # Caches are mutated only by the polling thread.
        self._artwork_enabled = enabled

    def close(self) -> None:
        self._manager = None
        self._manager_key = None
        loop = self._loop
        self._loop = None
        if loop is not None and not loop.is_closed():
            loop.close()

    def get_current_track(self) -> TrackInfo | None:
        if self._loop is None or self._loop.is_closed():
            self._loop = asyncio.new_event_loop()
        try:
            return self._loop.run_until_complete(
                asyncio.wait_for(self._get_current_track_async(), timeout=2.0)
            )
        except (TimeoutError, asyncio.TimeoutError) as exc:
            self._manager = None
            self._manager_key = None
            raise TransientPlaybackError("Windows media session timed out.") from exc
        except OSError as exc:
            self._manager = None
            self._manager_key = None
            if getattr(exc, "winerror", None) in WINDOWS_MEDIA_TRANSIENT_WINERRORS:
                raise TransientPlaybackError(str(exc)) from exc
            raise

    async def _get_current_track_async(self) -> TrackInfo | None:
        loop_key = (self._manager_class, id(asyncio.get_running_loop()))
        if self._manager is None or self._manager_key != loop_key:
            self._manager = await self._manager_class.request_async()
            self._manager_key = loop_key
        manager = self._manager
        session = self._pick_spotify_session(manager.get_current_session(), manager.get_sessions())
        if session is None:
            return None

        media = await session.try_get_media_properties_async()
        if media is None:
            return None

        timeline = session.get_timeline_properties()
        playback = session.get_playback_info()
        if timeline is None or playback is None:
            return None

        title = (media.title or "").strip()
        artist = (media.artist or "").strip()
        if not title:
            return None

        is_playing = playback.playback_status == self._playback_status.PLAYING
        progress_ms = self._timeline_position_ms(
            timeline.position,
            timeline.last_updated_time,
            advance=is_playing,
        )
        duration_ms = max(
            self._timedelta_to_ms(timeline.end_time) - self._timedelta_to_ms(timeline.start_time),
            0,
        )
        source_app = (session.source_app_user_model_id or "").strip() or "Spotify.exe"
        identity = (
            source_app,
            " ".join(artist.casefold().split()),
            " ".join(title.casefold().split()),
        )
        if identity == self._last_track_identity and self._last_track_duration_ms > 0:
            if duration_ms == 0 or abs(duration_ms - self._last_track_duration_ms) <= self._DURATION_JITTER_MS:
                duration_ms = self._last_track_duration_ms
        self._last_track_identity = identity
        self._last_track_duration_ms = duration_ms if duration_ms > 0 else 0

        album = (media.album_title or "").strip()
        track_id = stable_windows_track_id(
            source_app=source_app,
            artist=artist,
            title=title,
            duration_ms=duration_ms,
        )
        cover_data = await self._resolve_windows_cover(
            track_id=track_id,
            album=album,
            thumbnail=getattr(media, "thumbnail", None),
        )

        return TrackInfo(
            track_id=track_id,
            title=title,
            artist=artist or "Unknown artist",
            album=album,
            duration_ms=duration_ms,
            progress_ms=min(progress_ms, duration_ms) if duration_ms > 0 else progress_ms,
            is_playing=is_playing,
            cover_url=None,
            cover_data=cover_data,
        )

    def _clear_artwork_state(self) -> None:
        self._cover_cache.clear()
        self._cover_retry_at.clear()
        self._cover_retry_count.clear()
        self._pending_cover = None
        self._last_cover_track_id = None
        self._last_cover_album = ""
        self._last_cover_digest = None

    def _schedule_cover_retry(self, track_id: str, *, now: float) -> None:
        attempts = self._cover_retry_count.get(track_id, 0)
        delay = self._COVER_RETRY_DELAYS[min(attempts, len(self._COVER_RETRY_DELAYS) - 1)]
        self._cover_retry_count[track_id] = attempts + 1
        self._cover_retry_count.move_to_end(track_id)
        while len(self._cover_retry_count) > 8:
            self._cover_retry_count.popitem(last=False)
        self._cover_retry_at[track_id] = now + delay
        self._cover_retry_at.move_to_end(track_id)
        while len(self._cover_retry_at) > 8:
            self._cover_retry_at.popitem(last=False)

    def _remember_confirmed_cover(self, track_id: str, album: str, data: bytes, digest: bytes) -> None:
        self._cover_cache[track_id] = data
        self._cover_retry_at.pop(track_id, None)
        self._cover_retry_count.pop(track_id, None)
        self._pending_cover = None
        self._last_cover_track_id = track_id
        self._last_cover_album = album
        self._last_cover_digest = digest

    async def _resolve_windows_cover(self, *, track_id: str, album: str, thumbnail) -> bytes | None:
        if not self._artwork_enabled:
            self._clear_artwork_state()
            return None

        now = time.monotonic()
        cached = self._cover_cache.get(track_id)
        if cached is not None:
            self._pending_cover = None
            if self._last_cover_track_id != track_id:
                self._last_cover_digest = hashlib.sha256(cached).digest()
            self._last_cover_track_id = track_id
            self._last_cover_album = album
            return cached

        if self._pending_cover is not None and self._pending_cover[0] != track_id:
            self._pending_cover = None

        if self._pending_cover is not None:
            _, pending_data, pending_digest, next_check_at, checks_remaining = self._pending_cover
            if now < next_check_at:
                return pending_data
            fresh = await self._read_thumbnail_bytes(thumbnail)
            if fresh:
                fresh_digest = hashlib.sha256(fresh).digest()
                if fresh_digest != pending_digest:
                    self._remember_confirmed_cover(track_id, album, fresh, fresh_digest)
                    return fresh
                if checks_remaining <= 1:
                    self._remember_confirmed_cover(track_id, album, fresh, fresh_digest)
                    return fresh
                self._pending_cover = (
                    track_id,
                    pending_data,
                    pending_digest,
                    now + self._COVER_VERIFY_DELAY_SECONDS,
                    checks_remaining - 1,
                )
                return pending_data
            if checks_remaining <= 1:
                self._pending_cover = None
                self._schedule_cover_retry(track_id, now=now)
                return pending_data
            self._pending_cover = (
                track_id,
                pending_data,
                pending_digest,
                now + self._COVER_VERIFY_DELAY_SECONDS,
                checks_remaining - 1,
            )
            return pending_data

        if now < self._cover_retry_at.get(track_id, 0.0):
            return None

        read_bytes = await self._read_thumbnail_bytes(thumbnail)
        if not read_bytes:
            self._schedule_cover_retry(track_id, now=now)
            return None

        digest = hashlib.sha256(read_bytes).digest()
        same_as_prev_track = (
            self._last_cover_digest is not None
            and self._last_cover_track_id is not None
            and self._last_cover_track_id != track_id
            and digest == self._last_cover_digest
        )
        if same_as_prev_track:
            album_norm = album.casefold()
            prev_album_norm = self._last_cover_album.casefold()
            if album_norm and prev_album_norm and album_norm != prev_album_norm:
                # Spotify updated title/album before updating the SMTC thumbnail.
                self._schedule_cover_retry(track_id, now=now)
                return None
            # Same album or missing album metadata: show tentatively and verify shortly.
            self._cover_retry_at.pop(track_id, None)
            self._cover_retry_count.pop(track_id, None)
            self._pending_cover = (
                track_id,
                read_bytes,
                digest,
                now + self._COVER_VERIFY_DELAY_SECONDS,
                self._COVER_VERIFY_CHECKS,
            )
            return read_bytes

        self._remember_confirmed_cover(track_id, album, read_bytes, digest)
        return read_bytes

    @classmethod
    async def _read_thumbnail_bytes(cls, thumbnail) -> bytes | None:
        if thumbnail is None:
            return None
        stream = reader = input_stream = None
        deadline = time.monotonic() + cls._THUMBNAIL_READ_TIMEOUT_SECONDS
        try:
            data_reader = cls._data_reader_class
            if data_reader is None:
                from winsdk.windows.storage.streams import DataReader

                cls._data_reader_class = DataReader
                data_reader = DataReader

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            stream = await asyncio.wait_for(thumbnail.open_read_async(), timeout=remaining)
            size = int(stream.size)
            if size <= 0 or size > MAX_WINDOWS_COVER_BYTES:
                return None
            input_stream = stream.get_input_stream_at(0)
            reader = data_reader(input_stream)
            chunks: list[bytes] = []
            total = 0
            while total < size:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                loaded = int(await asyncio.wait_for(reader.load_async(size - total), timeout=remaining))
                if loaded <= 0:
                    break
                output = bytearray(loaded)
                reader.read_bytes(output)
                chunks.append(bytes(output))
                total += loaded
            if total != size:
                return None
            data = b"".join(chunks)
            return data or None
        except (AttributeError, OSError, RuntimeError, ValueError, TimeoutError, asyncio.TimeoutError):
            return None
        finally:
            for resource in (reader, input_stream, stream):
                close = getattr(resource, "close", None)
                if close is not None:
                    try:
                        close()
                    except (OSError, RuntimeError):
                        pass

    def _pick_spotify_session(self, current_session, sessions):
        if current_session is not None and self._is_spotify_session(current_session):
            return current_session

        for session in sessions:
            if self._is_spotify_session(session):
                return session
        return None

    @staticmethod
    def _is_spotify_session(session) -> bool:
        source_app = (session.source_app_user_model_id or "").lower()
        return "spotify" in source_app

    @staticmethod
    def _timedelta_to_ms(value) -> int:
        return max(int(value.total_seconds() * 1000), 0)

    def _timeline_position_ms(self, position, last_updated_time: datetime, advance: bool) -> int:
        progress_ms = self._timedelta_to_ms(position)
        if not advance or last_updated_time is None:
            return progress_ms

        updated_utc = last_updated_time.astimezone(timezone.utc)
        now_utc = datetime.now(timezone.utc)
        elapsed_ms = max(int((now_utc - updated_utc).total_seconds() * 1000), 0)
        return progress_ms + elapsed_ms


class SpotifyApiClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
    ) -> None:
        if not client_id or not client_secret or not redirect_uri:
            raise ValueError("Spotify credentials are incomplete in .env")

        import requests
        import spotipy
        from spotipy import SpotifyException
        from spotipy.oauth2 import SpotifyOAuth

        auth_manager = SpotifyOAuth(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            scope=SPOTIFY_SCOPES,
            cache_path=str(TOKEN_CACHE),
            open_browser=True,
        )
        # spotipy's own session reports every 5xx as a 429 and drops Retry-After.
        self._spotify = spotipy.Spotify(
            auth_manager=auth_manager,
            requests_session=requests.Session(),
            requests_timeout=3,
        )
        self._spotify_exception = SpotifyException
        self._rate_limited_until = 0.0

    def get_current_track(self) -> TrackInfo | None:
        cooldown_seconds = self._cooldown_seconds_remaining()
        if cooldown_seconds > 0:
            raise RuntimeError(
                f"Spotify API cooldown active. Try again in {cooldown_seconds} seconds."
            )

        try:
            payload = self._spotify.current_user_playing_track()
        except self._spotify_exception as exc:
            if exc.http_status == 429:
                cooldown = retry_after_seconds(exc.headers)
                self._rate_limited_until = time.monotonic() + cooldown
                raise RuntimeError(
                    f"Spotify API rate limit reached. Cooldown {cooldown} seconds."
                ) from exc
            if exc.http_status >= 500:
                raise TransientPlaybackError(str(exc)) from exc
            raise RuntimeError(str(exc)) from exc
        if not payload or not payload.get("item"):
            return None

        item = payload["item"]
        artists = item.get("artists") or []
        images = (item.get("album") or {}).get("images") or []
        artist_names = ", ".join(artist["name"] for artist in artists)

        return TrackInfo(
            # Spotify local files have no ID, only a URI.
            track_id=item.get("id") or item.get("uri") or f"local:{artist_names}:{item['name']}",
            title=item["name"],
            artist=artist_names,
            album=(item.get("album") or {}).get("name", ""),
            duration_ms=item.get("duration_ms", 0),
            progress_ms=payload.get("progress_ms") or 0,
            is_playing=payload.get("is_playing", False),
            cover_url=pick_cover_url(images),
            cover_data=None,
        )

    def raw_playback_state(self) -> dict[str, Any] | None:
        return self._spotify.current_playback()

    def _cooldown_seconds_remaining(self) -> int:
        remaining = math.ceil(self._rate_limited_until - time.monotonic())
        return remaining if remaining > 0 else 0


def create_playback_client(
    playback_source: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
) -> PlaybackClient:
    normalized_source = (playback_source or "").strip().lower()

    if normalized_source in {"", WINDOWS_PLAYBACK_SOURCE}:
        return WindowsMediaSpotifyClient()
    if normalized_source == SPOTIFY_API_PLAYBACK_SOURCE:
        return SpotifyApiClient(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
        )
    raise ValueError(
        f"Unsupported PLAYBACK_SOURCE={playback_source!r}. Use `{WINDOWS_PLAYBACK_SOURCE}` or `{SPOTIFY_API_PLAYBACK_SOURCE}`."
    )
