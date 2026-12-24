from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from PySide6.QtCore import QObject, QTimer, Signal

from .cinematic.preferences import needs_artwork
from .config import AppConfig, SPOTIFY_API_PLAYBACK_SOURCE
from .cover_art import CoverArtRepository
from .lyrics import LyricsRepository
from .models import LyricsData, TrackInfo
from .overlay import OverlayWindow
from .spotify_client import PlaybackClient, TransientPlaybackError
from .sync_engine import SyncEngine


@dataclass(slots=True)
class PlaybackSnapshot:
    track: TrackInfo | None = None
    lyrics: LyricsData | None = None


class PlaybackWorker(QObject):
    # The first argument is the worker itself, so late results can be ignored.
    refreshed = Signal(object, object)
    failed = Signal(object, str)

    # Error sesaat dari media session/COM tidak perlu ditampilkan ke user;
    # polling berikutnya biasanya langsung berhasil lagi.
    _TRANSIENT_WINERRORS = {-2147418110, -214741810}

    def __init__(
        self,
        playback_client: PlaybackClient,
        poll_interval_ms: int,
        previous: PlaybackWorker | None = None,
    ) -> None:
        super().__init__()
        self.playback_client = playback_client
        self.poll_interval_ms = poll_interval_ms
        self._previous = previous
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Ask the thread to finish without blocking the GUI on an in-flight poll."""
        self._stop_event.set()

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self) -> None:
        # Clients are not thread-safe; let the previous worker release this one first.
        if self._previous is not None:
            self._previous.join()
            self._previous = None
        try:
            while not self._stop_event.is_set():
                try:
                    track = self.playback_client.get_current_track()
                    if self._stop_event.is_set():
                        return
                    self.refreshed.emit(self, track)
                except Exception as exc:  # noqa: BLE001
                    if not self._stop_event.is_set() and not self._is_transient_error(exc):
                        self.failed.emit(self, str(exc))
                self._stop_event.wait(self.poll_interval_ms / 1000)
        finally:
            close = getattr(self.playback_client, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass

    def _is_transient_error(self, exc: Exception) -> bool:
        return isinstance(exc, TransientPlaybackError) or getattr(exc, "winerror", None) in self._TRANSIENT_WINERRORS


class LatestRequestWorker(QObject):
    """Keep at most one running and one replaceable pending request."""

    def __init__(self) -> None:
        super().__init__()
        self._request_lock = threading.Lock()
        self._pending = None
        self._running = False
        self._closed = False

    def fetch(self, track: TrackInfo, request_id: int) -> None:
        with self._request_lock:
            if self._closed:
                return
            self._pending = (track, request_id)
            if self._running:
                return
            self._running = True
        threading.Thread(target=self._dispatch, daemon=True).start()

    def cancel_pending(self) -> None:
        with self._request_lock:
            self._pending = None

    def close(self) -> None:
        with self._request_lock:
            if self._closed:
                return
            self._closed = True
            self._pending = None
            idle = not self._running
        if idle:
            self._close_repository()

    def _close_repository(self) -> None:
        repository = getattr(self, "repository", getattr(self, "lyrics_repository", None))
        close = getattr(repository, "close", None)
        if close is not None:
            close()

    def _dispatch(self) -> None:
        while True:
            with self._request_lock:
                request = self._pending
                self._pending = None
                if request is None:
                    self._running = False
                    closed = self._closed
                else:
                    closed = False
            if request is None:
                if closed:
                    self._close_repository()
                return
            try:
                self._run(*request)
            except Exception:
                logging.getLogger(__name__).exception("Background fetch failed")


class LyricsWorker(LatestRequestWorker):
    fetched = Signal(str, object, int)

    def __init__(self, lyrics_repository: LyricsRepository) -> None:
        super().__init__()
        self.lyrics_repository = lyrics_repository

    def _run(self, track: TrackInfo, request_id: int) -> None:
        try:
            lyrics = self.lyrics_repository.get_lyrics(
                artist=track.artist,
                title=track.title,
                duration_ms=track.duration_ms,
            )
        except Exception:
            logging.getLogger(__name__).exception("Lyrics fetch failed")
            lyrics = LyricsData(source="none", lines=[])
        self.fetched.emit(track.track_id, lyrics, request_id)


class CoverArtWorker(LatestRequestWorker):
    fetched = Signal(str, object, int)

    def __init__(self, repository: CoverArtRepository) -> None:
        super().__init__()
        self.repository = repository

    def _run(self, track: TrackInfo, request_id: int) -> None:
        try:
            data = self.repository.get_cover(track)
        except Exception:
            logging.getLogger(__name__).exception("Cover fetch failed")
            data = None
        self.fetched.emit(track.track_id, data, request_id)


class AppController(QObject):
    cinematic_frame = Signal(object)
    cinematic_artwork = Signal(object)
    playback_error = Signal(str)
    _RENDER_INTERVAL_MS = 50
    _MIN_RENDER_DELAY_MS = 16
    _RENDER_WAKE_CUSHION_MS = 5
    _MAX_LYRICS_RETRIES = 3
    _LYRICS_RETRY_DELAY_SECONDS = 4.0
    _COVER_RETRY_DELAYS = (1.0, 2.0, 5.0)
    _FETCHING_LYRICS_STATUS = "Fetching lyrics..."
    _SHUTDOWN_WAIT_SECONDS = 1.5

    def __init__(
        self,
        playback_client: PlaybackClient | None,
        lyrics_repository: LyricsRepository,
        overlay: OverlayWindow,
        config: AppConfig,
    ) -> None:
        super().__init__()
        self.playback_client = playback_client
        self.lyrics_repository = lyrics_repository
        self.overlay = overlay
        self.config = config
        self.cinematic_cover_preview = False
        self._sync_artwork_requirement()
        self.sync_engine = SyncEngine()
        self.snapshot = PlaybackSnapshot()
        self.worker: PlaybackWorker | None = None
        self._stopping_workers: list[PlaybackWorker] = []
        self.lyrics_worker = LyricsWorker(lyrics_repository)
        self.cover_worker = CoverArtWorker(CoverArtRepository())
        self._last_track_refresh_at = 0.0
        self._last_rendered_line: tuple[str, str] | None = None
        self._classic_frame = None
        self._classic_progress: int | None = None
        self._classic_progress_at = 0.0
        self._cinematic_signature = None
        self._cinematic_progress: int | None = None
        self._cinematic_progress_at = 0.0
        self._cinematic_was_playing = False
        self._last_overlay_track_key = None
        self._last_overlay_status_key = None
        self._lyrics_request_id = 0
        self._lyrics_retry_count = 0
        self._lyrics_retry_due_at = 0.0
        self._cover_request_id = 0
        self._cover_retry_due_at = 0.0
        self._cover_retry_count = 0
        self._cover_loaded_track_id: str | None = None
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(self._RENDER_INTERVAL_MS)
        self._render_timer.timeout.connect(self._render_current_state)
        self.lyrics_worker.fetched.connect(self._apply_fetched_lyrics)
        self.cover_worker.fetched.connect(self._apply_fetched_cover)

    def start(self) -> None:
        if self.playback_client is None:
            self.overlay.set_track(None)
            self.overlay.set_lines(*self._playback_unavailable_lines())
            return
        self._render_current_state()
        self._start_worker()

    def stop(self) -> None:
        self._stopping_workers = [worker for worker in self._stopping_workers if worker.is_alive()]
        if self.worker is not None:
            self.worker.stop()
            self._stopping_workers.append(self.worker)
            self.worker = None
        self._render_timer.stop()
        self._lyrics_request_id += 1
        self._cover_request_id += 1
        self.lyrics_worker.cancel_pending()
        self.cover_worker.cancel_pending()

    def shutdown(self) -> None:
        """Close sessions after in-flight fetches finish; wait only briefly for polling."""
        self.stop()
        self.lyrics_worker.close()
        self.cover_worker.close()
        deadline = time.monotonic() + self._SHUTDOWN_WAIT_SECONDS
        for worker in self._stopping_workers:
            worker.join(max(0.0, deadline - time.monotonic()))

    def apply_config(self, config: AppConfig) -> None:
        """Apply updated settings immediately and reschedule lyric rendering."""
        self.config = config
        self._sync_artwork_requirement()
        self._cinematic_signature = None
        self._render_current_state()

    def reconnect(
        self,
        playback_client: PlaybackClient | None,
        config: AppConfig,
        unavailable_message: str | None = None,
        start_polling: bool = True,
    ) -> None:
        self.stop()
        self._classic_frame = None
        self._classic_progress = None
        self._classic_progress_at = 0.0
        self._cinematic_signature = None
        self._cinematic_progress = None
        self._cinematic_progress_at = 0.0
        self._cinematic_was_playing = False
        self._last_overlay_track_key = None
        self._last_overlay_status_key = None
        self.playback_client = playback_client
        self.config = config
        self._sync_artwork_requirement()
        self.snapshot = PlaybackSnapshot()
        self._lyrics_request_id += 1
        self._lyrics_retry_count = 0
        self._lyrics_retry_due_at = 0.0
        self._cover_request_id += 1
        self._cover_retry_due_at = 0.0
        self._cover_retry_count = 0
        self._cover_loaded_track_id = None
        self.sync_engine.set_lyrics(LyricsData(source="none", lines=[]))
        self._render_current_state()
        self.overlay.load_config_values(config)
        if self.playback_client is None:
            self.overlay.set_track(None)
            primary, secondary = self._playback_unavailable_lines()
            self.overlay.set_lines(unavailable_message or primary, secondary)
            return

        self.overlay.show_status("Playback client ready — waiting for Spotify")
        if start_polling:
            self.start()

    def pause_polling(self) -> None:
        self.stop()

    def resume_polling(self) -> None:
        if self.playback_client is None:
            return
        track = self.snapshot.track
        if track is not None:
            if self.snapshot.lyrics is None or self.snapshot.lyrics.source == "loading":
                self._request_lyrics(track)
            if self._needs_cover() and self._cover_retry_due_at:
                self._request_album_cover(track)
            self._render_current_state()
        self._start_worker()

    def refresh(self, track: TrackInfo | None) -> None:
        if track is None:
            self._last_track_refresh_at = 0.0
            self._last_rendered_line = None
            self._lyrics_request_id += 1
            self._lyrics_retry_count = 0
            self._lyrics_retry_due_at = 0.0
            self._cover_request_id += 1
            self._cover_retry_due_at = 0.0
            self._cover_retry_count = 0
            self._cover_loaded_track_id = None
            was_empty = self._last_overlay_track_key == ("none",)
            self.snapshot = PlaybackSnapshot(track=None, lyrics=LyricsData(source="none", lines=[]))
            self.sync_engine.set_lyrics(self.snapshot.lyrics)
            if not was_empty:
                self._last_overlay_track_key = ("none",)
                self._last_overlay_status_key = ("status", "")
                self.overlay.set_track(None)
                self.overlay.set_album_cover(None)
                self.overlay.set_lines("", "")
                self.overlay.show_status("")
            self._render_current_state()
            return

        track_changed = self.snapshot.track is None or self.snapshot.track.track_id != track.track_id

        if track_changed:
            self._lyrics_retry_count = 0
            self._lyrics_retry_due_at = 0.0
            self._last_rendered_line = None
            self.snapshot = PlaybackSnapshot(track=track, lyrics=LyricsData(source="none", lines=[]))
            self._cover_request_id += 1
            self._cover_retry_due_at = 0.0
            self._cover_retry_count = 0
            self._cover_loaded_track_id = None
            self.overlay.set_album_cover(None)
            if self._needs_cover():
                self._request_album_cover(track)
            self._request_lyrics(track)
        else:
            artwork_updated = bool(track.cover_data) and track.cover_data != self.snapshot.track.cover_data
            self.snapshot.track = track
            self._retry_lyrics_if_needed(track)
            if self._needs_cover():
                if artwork_updated:
                    self._request_album_cover(track)
                elif self._cover_retry_due_at and time.monotonic() >= self._cover_retry_due_at:
                    self._request_album_cover(track)

        self._last_track_refresh_at = time.monotonic()
        lyrics_source = self.snapshot.lyrics.source if self.snapshot.lyrics else ""
        overlay_track_key = (track.track_id, track.title, track.artist, track.is_playing, lyrics_source)
        if overlay_track_key != self._last_overlay_track_key:
            self._last_overlay_track_key = overlay_track_key
            self.overlay.set_track(track, lyrics_source=lyrics_source)

        if not track.is_playing:
            status_key = ("paused",)
            if status_key != self._last_overlay_status_key:
                self._last_overlay_status_key = status_key
                self.overlay.set_paused()
        elif self._should_show_fetching_status():
            status_key = ("status", self._FETCHING_LYRICS_STATUS)
            if status_key != self._last_overlay_status_key:
                self._last_overlay_status_key = status_key
                self.overlay.show_status(self._FETCHING_LYRICS_STATUS)
        else:
            status_key = ("status", "")
            if status_key != self._last_overlay_status_key:
                self._last_overlay_status_key = status_key
                self.overlay.show_status("")

        self._render_current_state()

    def refresh_album_cover(self) -> None:
        self._sync_artwork_requirement()
        self.cover_worker.cancel_pending()
        self._cover_request_id += 1
        self._cover_retry_due_at = 0.0
        self._cover_retry_count = 0
        self._cover_loaded_track_id = None
        self.overlay.set_album_cover(None)
        self.cinematic_artwork.emit(None)
        track = self.snapshot.track
        if self._needs_cover() and track is not None:
            self._request_album_cover(track)

    def _needs_cover(self) -> bool:
        return self.config.show_album_cover or getattr(self, "cinematic_cover_preview", False) or (
            self.config.cinematic_enabled and needs_artwork(self.config.cinematic_options)
        )

    def _sync_artwork_requirement(self) -> None:
        setter = getattr(self.playback_client, "set_artwork_enabled", None)
        if setter is not None:
            setter(self._needs_cover())

    def _request_album_cover(self, track: TrackInfo) -> None:
        self._cover_request_id += 1
        self._cover_retry_due_at = float("inf")
        self.cover_worker.fetch(track, self._cover_request_id)

    def _schedule_cover_retry(self) -> None:
        count = getattr(self, "_cover_retry_count", 0)
        delay = self._COVER_RETRY_DELAYS[min(count, len(self._COVER_RETRY_DELAYS) - 1)]
        self._cover_retry_count = count + 1
        self._cover_retry_due_at = time.monotonic() + delay

    def _apply_fetched_cover(self, track_id: str, data: bytes | None, request_id: int) -> None:
        track = self.snapshot.track
        if track is None or track.track_id != track_id or request_id != self._cover_request_id:
            return
        if not self._needs_cover():
            return
        loaded_track_id = getattr(self, "_cover_loaded_track_id", None)
        if not data:
            if loaded_track_id == track_id:
                self._cover_retry_due_at = 0.0
                return
            self._schedule_cover_retry()
            self.overlay.set_album_cover(None)
            self.cinematic_artwork.emit(None)
            return
        overlay_result = self.overlay.set_album_cover(data if self.config.show_album_cover else None)
        if self.config.show_album_cover and overlay_result is False:
            if loaded_track_id != track_id:
                self._schedule_cover_retry()
                self.cinematic_artwork.emit(None)
            return
        self._cover_retry_due_at = 0.0
        self._cover_retry_count = 0
        self._cover_loaded_track_id = track_id
        self.cinematic_artwork.emit(data)

    def show_error(self, message: str) -> None:
        formatted = self._format_error_message(message)
        self._last_overlay_status_key = ("error", formatted)
        self.playback_error.emit(formatted)
        self.overlay.show_status(formatted)

    def _apply_fetched_lyrics(self, track_id: str, lyrics: LyricsData, request_id: int) -> None:
        current_track = self.snapshot.track
        if current_track is None:
            return
        if request_id != self._lyrics_request_id or current_track.track_id != track_id:
            return

        self.snapshot.lyrics = lyrics
        self.sync_engine.set_lyrics(lyrics)
        self._last_rendered_line = None
        self._cinematic_signature = None
        self._last_overlay_track_key = (
            current_track.track_id,
            current_track.title,
            current_track.artist,
            current_track.is_playing,
            lyrics.source,
        )
        self.overlay.set_track(current_track, lyrics_source=lyrics.source)
        if lyrics.is_empty:
            if not lyrics.retryable:
                self._lyrics_retry_count = self._MAX_LYRICS_RETRIES
                self._lyrics_retry_due_at = 0.0
                self.overlay.show_no_lyrics_notice()
                self._last_overlay_status_key = ("status", "")
                self.overlay.show_status("")
            else:
                self._lyrics_retry_count += 1
                self._lyrics_retry_due_at = time.monotonic() + self._LYRICS_RETRY_DELAY_SECONDS
                if self._lyrics_retry_count >= self._MAX_LYRICS_RETRIES:
                    self.overlay.show_no_lyrics_notice()
                    self._last_overlay_status_key = ("status", "")
                    self.overlay.show_status("")
                else:
                    self._last_overlay_status_key = ("status", self._FETCHING_LYRICS_STATUS)
                    self.overlay.show_status(self._FETCHING_LYRICS_STATUS)
        else:
            self._lyrics_retry_count = 0
            self._lyrics_retry_due_at = 0.0
            self._last_overlay_status_key = ("status", "")
            self.overlay.show_status("")

        if current_track.is_playing and not lyrics.is_empty:
            self._last_overlay_status_key = ("status", "")
            self.overlay.show_status("")

        self._render_current_state()

    def _request_lyrics(self, track: TrackInfo) -> None:
        self._lyrics_request_id += 1
        self._lyrics_retry_due_at = 0.0
        loading_lyrics = LyricsData(source="loading", lines=[])
        self.snapshot.lyrics = loading_lyrics
        self.sync_engine.set_lyrics(loading_lyrics)
        self._cinematic_signature = None
        self._last_overlay_status_key = ("status", self._FETCHING_LYRICS_STATUS)
        self.overlay.show_status(self._FETCHING_LYRICS_STATUS)
        self.lyrics_worker.fetch(track, self._lyrics_request_id)

    def refetch_missing_lyrics(self) -> None:
        """Look up the current track again, e.g. after LRCLIB has been enabled."""
        track = self.snapshot.track
        lyrics = self.snapshot.lyrics
        if track is None or lyrics is None or not lyrics.is_empty:
            return
        self._lyrics_retry_count = 0
        self._request_lyrics(track)
        self._render_current_state()

    def _retry_lyrics_if_needed(self, track: TrackInfo) -> None:
        lyrics = self.snapshot.lyrics
        if lyrics is None or lyrics.source != "none" or not lyrics.retryable:
            return
        if self._lyrics_retry_count >= self._MAX_LYRICS_RETRIES:
            return
        if time.monotonic() < self._lyrics_retry_due_at:
            return

        self._request_lyrics(track)

    def _start_worker(self) -> None:
        if self.playback_client is None:
            return
        if self.worker is not None:
            return

        previous = self._stopping_workers[-1] if self._stopping_workers else None
        if previous is not None and previous.playback_client is not self.playback_client:
            previous = None
        self.worker = PlaybackWorker(
            playback_client=self.playback_client,
            poll_interval_ms=self.config.poll_interval_ms,
            previous=previous,
        )
        self.worker.refreshed.connect(self._on_worker_refreshed)
        self.worker.failed.connect(self._on_worker_failed)
        self.worker.start()

    def _on_worker_refreshed(self, worker: PlaybackWorker, track: TrackInfo | None) -> None:
        if worker is self.worker:
            self.refresh(track)

    def _on_worker_failed(self, worker: PlaybackWorker, message: str) -> None:
        if worker is self.worker:
            self.show_error(message)

    def _sync_render_timer(self, track: TrackInfo | None, adjusted_progress_ms: int, next_line) -> None:
        if track is None or not track.is_playing or next_line is None:
            if self._render_timer.isActive():
                self._render_timer.stop()
            return

        remaining_ms = next_line.timestamp_ms - adjusted_progress_ms
        delay_ms = max(self._MIN_RENDER_DELAY_MS, remaining_ms + self._RENDER_WAKE_CUSHION_MS)
        self._render_timer.start(delay_ms)

    def _render_current_state(self) -> None:
        track = self.snapshot.track
        if track is None:
            self._render_timer.stop()
            self._render_cinematic_state(0, -1)
            self._classic_frame = None
            self._classic_progress = None
            self._classic_progress_at = 0.0
            return

        now = time.monotonic()
        estimated_progress_ms = self._estimated_progress_ms(track)
        adjusted_progress_ms = max(0, estimated_progress_ms + self.config.lyric_offset_ms)
        active_index, active_line = self.sync_engine.current_line(adjusted_progress_ms)
        next_line = self.sync_engine.next_line(active_index)
        self._sync_render_timer(track, adjusted_progress_ms, next_line)
        self._render_cinematic_state(adjusted_progress_ms, active_index, now=now)
        rendered_line = (
            active_line.text if active_line else "",
            next_line.text if next_line else "",
        )

        identity = (track.track_id, active_index, track.is_playing)
        previous_identity = self._classic_frame
        was_playing = bool(previous_identity and previous_identity[2])
        if self._classic_progress is None:
            discontinuity = False
        else:
            expected_progress = self._classic_progress
            if was_playing and self._classic_progress_at > 0.0:
                expected_progress += max(0, int((now - self._classic_progress_at) * 1000))
            discontinuity = (
                adjusted_progress_ms < self._classic_progress - 200
                or adjusted_progress_ms > expected_progress + 1500
            )
        self._classic_progress = adjusted_progress_ms
        self._classic_progress_at = now
        self._classic_frame = identity
        if rendered_line == self._last_rendered_line and identity == previous_identity and not discontinuity:
            return

        sequential = (
            previous_identity is not None
            and track.is_playing
            and previous_identity[2]
            and previous_identity[0] == track.track_id
            and active_index == previous_identity[1] + 1
            and not discontinuity
        )
        remaining = next_line.timestamp_ms - adjusted_progress_ms if next_line else 1000
        duration = max(0, min(360, int(remaining * 0.45))) if sequential else 0
        self._last_rendered_line = rendered_line
        self.overlay.set_lines(*rendered_line, transition_ms=duration)

    def _render_cinematic_state(self, progress: int, index: int, *, now: float | None = None) -> None:
        track = self.snapshot.track
        lyrics = self.snapshot.lyrics
        lines = lyrics.lines if lyrics else []
        message = ""
        if not track:
            message = "Waiting for Spotify playback"
        elif not lines:
            message = "Fetching lyrics…" if self._should_show_fetching_status() else "No synced lyrics found"
        elif index < 0:
            message = "♪"
        elif not lines[index].text.strip():
            message = "♪"

        now = time.monotonic() if now is None else now
        playing = bool(track and track.is_playing)
        track_id = track.track_id if track else ""
        signature = (
            track_id,
            track.title if track else "Lyricfy",
            track.artist if track else "Open Spotify to start",
            playing,
            index,
            message,
            id(lines),
            len(lines),
        )
        if self._cinematic_progress is None:
            discontinuity = False
        else:
            expected_progress = self._cinematic_progress
            if self._cinematic_was_playing and self._cinematic_progress_at > 0.0:
                expected_progress += max(0, int((now - self._cinematic_progress_at) * 1000))
            discontinuity = (
                progress < self._cinematic_progress - 200
                or progress > expected_progress + 1500
            )
        self._cinematic_progress = progress
        self._cinematic_progress_at = now
        self._cinematic_was_playing = playing
        if signature == self._cinematic_signature and not discontinuity:
            return

        self._cinematic_signature = signature
        rows = [
            {"index": i, "text": lines[i].text}
            for i in range(max(0, index - 2), min(len(lines), index + 3))
        ]
        remaining = lines[index + 1].timestamp_ms - progress if index + 1 < len(lines) else 1000
        self.cinematic_frame.emit({
            "track": track_id,
            "title": track.title if track else "Lyricfy",
            "artist": track.artist if track else "Open Spotify to start",
            "playing": playing,
            "index": index,
            "rows": rows,
            "progress": progress,
            "remaining": remaining,
            "message": message,
        })

    def _estimated_progress_ms(self, track: TrackInfo) -> int:
        if not track.is_playing or self._last_track_refresh_at <= 0:
            return track.progress_ms

        elapsed_ms = int((time.monotonic() - self._last_track_refresh_at) * 1000)
        progress_ms = track.progress_ms + max(0, elapsed_ms)
        # Windows can report a duration of 0 until the timeline is ready.
        return min(track.duration_ms, progress_ms) if track.duration_ms > 0 else progress_ms

    def _format_error_message(self, message: str) -> str:
        normalized = message.strip()
        lowered = normalized.lower()

        if "cooldown active" in lowered or "cooldown " in lowered:
            return normalized
        if "429" in lowered or "rate limit" in lowered or "too many requests" in lowered:
            return "Spotify API rate limit reached. Please try again shortly."
        if "connectionerror" in lowered or "failed to establish a new connection" in lowered:
            return "Failed to connect to the Spotify API."
        if normalized:
            return normalized
        return "An error occurred while fetching Spotify data."

    def _should_show_fetching_status(self) -> bool:
        lyrics = self.snapshot.lyrics
        if lyrics is None:
            return False
        return lyrics.source in {"loading", "none"} and self._lyrics_retry_count < self._MAX_LYRICS_RETRIES

    def _playback_unavailable_lines(self) -> tuple[str, str]:
        if self.config.playback_source == SPOTIFY_API_PLAYBACK_SOURCE:
            return (
                "Fill Spotify API credentials in Settings",
                "Then press Ctrl+R to retry",
            )
        return (
            "Open Spotify desktop and start playback",
            "Then press Ctrl+R to retry",
        )
