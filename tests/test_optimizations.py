from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest

from lyric_overlay import lyrics as lyrics_module
from lyric_overlay.app_controller import AppController, PlaybackSnapshot
from lyric_overlay.cinematic.preferences import DEFAULTS
from lyric_overlay.cinematic.window import CinematicWindow
from lyric_overlay.config import default_config
from lyric_overlay.cover_art import CoverArtRepository
from lyric_overlay.lyrics import LyricsRepository
from lyric_overlay.models import LyricLine, LyricsData, TrackInfo
from lyric_overlay.overlay import OverlayWindow, create_application
from lyric_overlay.platform import taskbar_accessibility
from lyric_overlay.spotify_client import WindowsMediaSpotifyClient


def _jpeg_bytes(width: int = 640, height: int = 640, color: str = "#3366AA") -> bytes:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "JPEG", 90)
    buffer.close()
    return bytes(data)


def test_exact_local_lrc_skips_directory_index_scan(tmp_path, monkeypatch):
    lrc_dir = tmp_path / "lrc"
    fetched_dir = lrc_dir / "downloaded"
    fetched_dir.mkdir(parents=True)
    (fetched_dir / "Coldplay - Yellow.lrc").write_text("[00:01.00]Look at the stars\n", encoding="utf-8")
    monkeypatch.setattr(lyrics_module, "LRC_DIR", lrc_dir)
    monkeypatch.setattr(lyrics_module, "FETCHED_LRC_DIR", fetched_dir)

    repo = LyricsRepository(lrclib_enabled=False)
    monkeypatch.setattr(repo, "_get_local_index", lambda: (_ for _ in ()).throw(AssertionError("should not scan")))
    result = repo.get_lyrics("Coldplay", "Yellow", 267000)
    assert not result.is_empty
    assert result.lines[0].text == "Look at the stars"


def test_fuzzy_local_lrc_uses_title_index_and_invalidates(tmp_path, monkeypatch):
    lrc_dir = tmp_path / "lrc"
    fetched_dir = lrc_dir / "downloaded"
    fetched_dir.mkdir(parents=True)
    (fetched_dir / "24kGoldn - Mood (feat. iann dior).lrc").write_text("[00:02.00]Why you always in a mood\n", encoding="utf-8")
    monkeypatch.setattr(lyrics_module, "LRC_DIR", lrc_dir)
    monkeypatch.setattr(lyrics_module, "FETCHED_LRC_DIR", fetched_dir)

    repo = LyricsRepository(lrclib_enabled=False)
    result = repo._load_local_lrc("24kGoldn", "Mood feat iann dior")
    assert not result.is_empty
    assert repo._local_index is not None

    # Warm index lookup should not rebuild index.
    original_index = repo._local_index
    assert repo._matching_local_lrc_paths("24kGoldn", "Mood feat iann dior")
    assert repo._local_index is original_index

    # Saving and clearing invalidate the index.
    repo._save_fetched_lrc("Artist", "New Song", "[00:01.00]Line")
    assert repo._local_index is None
    assert not repo._load_local_lrc("Artist", "New Song").is_empty
    assert repo.clear_downloaded_cache() >= 1
    assert repo._local_index is None


def test_lrclib_timeout_no_search_fallback_and_404_negative_cached(tmp_path, monkeypatch):
    lrc_dir = tmp_path / "lrc"
    fetched_dir = lrc_dir / "downloaded"
    fetched_dir.mkdir(parents=True)
    monkeypatch.setattr(lyrics_module, "LRC_DIR", lrc_dir)
    monkeypatch.setattr(lyrics_module, "FETCHED_LRC_DIR", fetched_dir)

    repo = LyricsRepository(lrclib_enabled=True, auto_save_fetched_lrc=False)

    # 1. Timeout on /api/get must NOT also call /api/search, and remains retryable.
    urls: list[str] = []

    def fail_timeout(url, **kwargs):
        urls.append(url)
        raise requests.Timeout("timed out")

    monkeypatch.setattr(repo._session, "get", fail_timeout)
    miss = repo.get_lyrics("Artist", "Timeout Song", 180000)
    assert miss.is_empty and miss.retryable is True
    assert urls == ["https://lrclib.net/api/get"]

    # 2. Confirmed 404 + empty search is cached as non-retryable and skips repeat HTTP calls.
    urls.clear()

    def not_found(url, **kwargs):
        urls.append(url)
        if url.endswith("/api/get"):
            return SimpleNamespace(status_code=404, json=lambda: {})
        return SimpleNamespace(status_code=200, json=lambda: [])

    monkeypatch.setattr(repo._session, "get", not_found)
    first = repo.get_lyrics("Artist", "Instrumental Track", 180000)
    assert first.is_empty and first.retryable is False
    assert urls == ["https://lrclib.net/api/get", "https://lrclib.net/api/search"]

    urls.clear()
    second = repo.get_lyrics("Artist", "Instrumental Track", 180000)
    assert second.is_empty and second.retryable is False
    assert urls == []
    repo.close()


def test_windows_media_client_reuses_loop_and_session_manager(monkeypatch):
    client = WindowsMediaSpotifyClient()
    client.set_artwork_enabled(False)
    media = SimpleNamespace(title="Song", artist="Artist", album_title="Album", thumbnail=None)

    async def properties():
        return media

    timeline = SimpleNamespace(
        position=timedelta(seconds=5),
        start_time=timedelta(0),
        end_time=timedelta(seconds=100),
        last_updated_time=datetime.now(timezone.utc),
    )
    session = SimpleNamespace(
        source_app_user_model_id="Spotify.exe",
        try_get_media_properties_async=properties,
        get_timeline_properties=lambda: timeline,
        get_playback_info=lambda: SimpleNamespace(playback_status=client._playback_status.PLAYING),
    )
    requests_count = 0

    class FakeManager:
        @staticmethod
        async def request_async():
            nonlocal requests_count
            requests_count += 1
            return SimpleNamespace(get_current_session=lambda: session, get_sessions=lambda: [session])

    client._manager_class = FakeManager
    try:
        loops = set()
        for _ in range(5):
            track = client.get_current_track()
            assert track is not None and track.title == "Song"
            loops.add(id(client._loop))
        assert len(loops) == 1
        assert requests_count == 1
    finally:
        loop_before_close = client._loop
        client.close()
        assert loop_before_close is not None and loop_before_close.is_closed()
        assert client._manager is None


def test_cover_art_repository_does_not_duplicate_windows_bytes():
    repo = CoverArtRepository()
    track = TrackInfo("id", "Title", "Artist", "Album", 1000, 0, True, cover_data=b"windows-thumb")
    assert repo.get_cover(track) == b"windows-thumb"
    assert len(repo._cache) == 0
    repo.close()


def test_controller_adaptive_render_timer_and_poll_dedup():
    create_application()

    class TrackingOverlay:
        def __init__(self):
            self.set_track_calls = 0
            self.set_lines_calls = 0
            self.no_lyrics_notices = 0

        def set_track(self, *args, **kwargs):
            self.set_track_calls += 1

        def set_album_cover(self, data):
            pass

        def set_lines(self, *args, **kwargs):
            self.set_lines_calls += 1

        def show_status(self, message):
            pass

        def set_paused(self):
            pass

        def show_no_lyrics_notice(self):
            self.no_lyrics_notices += 1

    overlay = TrackingOverlay()
    config = default_config()
    controller = AppController(None, LyricsRepository(lrclib_enabled=False), overlay, config)
    frames = []
    controller.cinematic_frame.connect(frames.append)
    try:
        track = TrackInfo("song", "Song", "Artist", "Album", 60000, 1000, True)
        lyrics = LyricsData("local", [LyricLine(0, "Line 0"), LyricLine(5000, "Line 1")])
        controller.snapshot = PlaybackSnapshot(track, lyrics)
        controller.sync_engine.set_lyrics(lyrics)
        controller._last_track_refresh_at = time.monotonic()

        # Playing with upcoming line -> single-shot timer scheduled ~4000ms ahead.
        controller.refresh(track)
        assert controller._render_timer.isActive()
        assert controller._render_timer.isSingleShot()
        assert controller._render_timer.interval() > 1000
        assert overlay.set_track_calls == 1
        assert len(frames) == 1

        # Repeated unchanged polls do NOT re-call set_track or emit cinematic_frame.
        for ms in (1200, 1400, 1600):
            controller.refresh(replace(track, progress_ms=ms))
        assert overlay.set_track_calls == 1
        assert len(frames) == 1

        # Pausing stops the render timer completely (0 idle wakeups).
        controller.refresh(replace(track, is_playing=False, progress_ms=1600))
        assert not controller._render_timer.isActive()
        assert overlay.set_track_calls == 2

        # apply_config immediately reflects lyric_offset_ms change.
        controller.apply_config(replace(config, lyric_offset_ms=4000))
        assert controller._classic_frame[1] == 1

        # Non-retryable empty lyrics immediately show no-lyrics notice without retrying.
        controller._lyrics_request_id = 7
        controller._lyrics_retry_count = 0
        controller._apply_fetched_lyrics("song", LyricsData("none", [], retryable=False), 7)
        assert overlay.no_lyrics_notices == 1
        assert controller._lyrics_retry_count >= controller._MAX_LYRICS_RETRIES
    finally:
        controller.shutdown()


def test_overlay_pixmap_cache_placement_timer_and_nonvisual_edit_guard(monkeypatch):
    app = create_application()
    overlay = OverlayWindow()
    overlay.load_config_values(default_config())
    try:
        # In free mode, placement timer stays stopped.
        assert not overlay._placement_timer.isActive()
        overlay.show()
        app.processEvents()
        assert not overlay._placement_timer.isActive()

        # Rounded cover pixmap is cached across repeated calls.
        overlay.set_album_cover(_jpeg_bytes(200, 200))
        assert overlay._album_cover_source is not None
        p1 = overlay._rounded_cover_pixmap(overlay._album_cover_source, 48)
        p2 = overlay._rounded_cover_pixmap(overlay._album_cover_source, 48)
        assert p1.cacheKey() == p2.cacheKey()

        # Non-visual edits in Settings do NOT re-run apply_config_theme / setStyleSheet.
        overlay.toggle_settings()
        overlay._resize_animation.setCurrentTime(overlay._resize_animation.duration())
        calls = []
        original_apply = overlay.apply_config_theme
        monkeypatch.setattr(overlay, "apply_config_theme", lambda cfg: (calls.append(cfg), original_apply(cfg)))
        overlay.client_id_input.setText("my-spotify-client-id")
        overlay.lyric_offset_input.setText("250")
        assert calls == []
    finally:
        overlay.allow_exit()
        overlay.close()
        overlay.deleteLater()
        app.processEvents()


def test_cinematic_image_provider_serves_downscaled_cover_without_base64():
    app = create_application()
    window = CinematicWindow(dict(DEFAULTS, show_cover=True, show_info=True))
    try:
        window.resize(520, 420)
        window.show()
        window.bridge.set_artwork(_jpeg_bytes(640, 640, "#E04030"))
        assert window.bridge.artwork.startswith("image://cover/")
        assert "base64" not in window.bridge.artwork
        image = window.bridge.artwork_image()
        assert not image.isNull()
        assert max(image.width(), image.height()) <= 104
        QTest.qWait(100)
        grabbed = window.grabWindow()
        assert not grabbed.isNull()
        assert window.status() == window.Status.Ready
    finally:
        window.hide()
        window.deleteLater()
        app.processEvents()


def test_startup_defers_updater_cryptography_and_requests():
    code = """
import json, sys
from lyric_overlay.overlay import OverlayWindow, create_application
from lyric_overlay.app_controller import AppController
from lyric_overlay.cinematic.manager import CinematicManager
from lyric_overlay.lyrics import LyricsRepository
from lyric_overlay.config import default_config
app = create_application()
w = OverlayWindow(); w.load_config_values(default_config())
c = AppController(None, LyricsRepository(), w, default_config())
m = CinematicManager(w, c)
print(json.dumps({
    "updater": "lyric_overlay.updater" in sys.modules,
    "cryptography": "cryptography" in sys.modules,
    "requests": "requests" in sys.modules,
    "qtquick": "PySide6.QtQuick" in sys.modules,
}))
c.shutdown(); w.allow_exit(); w.close()
"""
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    output = subprocess.check_output([sys.executable, "-c", code], env=env, text=True, timeout=30)
    loaded = json.loads(output.strip().splitlines()[-1])
    assert loaded == {"updater": False, "cryptography": False, "requests": False, "qtquick": False}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows COM UI Automation test")
def test_taskbar_accessibility_com_uia_and_cache_invalidation():
    import ctypes

    hwnd = ctypes.windll.user32.FindWindowW("Shell_TrayWnd", None)
    if not hwnd:
        pytest.skip("No Windows taskbar window found")
    controls = taskbar_accessibility._query_uia_com(int(hwnd))
    assert isinstance(controls, list)
    taskbar_accessibility._cache[int(hwnd)] = (time.monotonic(), controls)
    taskbar_accessibility.invalidate_controls(int(hwnd))
    assert int(hwnd) not in taskbar_accessibility._cache
