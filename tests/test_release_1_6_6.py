"""Regression tests for the playback, lyric and lifecycle fixes in v1.6.6."""
import http.server
import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QEventLoop, QTimer

from lyric_overlay import lyrics as lyrics_module
from lyric_overlay import main as main_module
from lyric_overlay import spotify_client, updater
from lyric_overlay.app_controller import AppController
from lyric_overlay.cinematic.manager import CinematicManager
from lyric_overlay.config import DOWNLOADER_TOKEN_CACHE, TOKEN_CACHE, default_config
from lyric_overlay.lyrics import LyricsRepository, parse_lrc
from lyric_overlay.models import LyricLine, LyricsData, TrackInfo
from lyric_overlay.overlay import OverlayWindow, create_application
from lyric_overlay.single_instance import SingleInstance


def wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "Condition not met before timeout"
        loop = QEventLoop()
        QTimer.singleShot(10, loop.quit)
        loop.exec()


def make_track(**updates):
    values = dict(track_id="song", title="Song", artist="Artist", album="Album",
                  duration_ms=200000, progress_ms=0, is_playing=True)
    values.update(updates)
    return TrackInfo(**values)


@pytest.fixture
def app():
    return create_application()


@pytest.fixture
def lrc_dirs(tmp_path, monkeypatch):
    fetched = tmp_path / "lrc" / "downloaded"
    fetched.mkdir(parents=True)
    monkeypatch.setattr(lyrics_module, "LRC_DIR", tmp_path / "lrc")
    monkeypatch.setattr(lyrics_module, "FETCHED_LRC_DIR", fetched)
    return tmp_path / "lrc", fetched


# Lyrics


@pytest.mark.parametrize("width", [200, 300, 400, 500])
def test_wrapped_lyric_keeps_word_order(app, width):
    overlay = OverlayWindow()
    text = "I never thought that I would find myself in bed amongst the extraordinarily beautiful stones I know"
    try:
        shown = overlay._format_compact_text(text, available_width=width)
        assert "\n" in shown
        assert text.startswith(shown.replace("\n", " ").rstrip("\u2026").strip())
    finally:
        overlay.allow_exit()
        overlay.close()
        overlay.deleteLater()


@pytest.mark.parametrize("data,expected", [
    ("[00:01.00]Déjà".encode("utf-8"), "Déjà"),
    ("[00:01.00]Déjà".encode("utf-8-sig"), "Déjà"),
    ("[00:01.00]Déjà".encode("utf-16"), "Déjà"),
    ("[00:01.00]Déjà".encode("cp1252"), "Déjà"),
])
def test_local_lrc_encodings(lrc_dirs, monkeypatch, data, expected):
    monkeypatch.setattr(lyrics_module.locale, "getencoding", lambda: "cp1252")
    (lrc_dirs[0] / "Artist - Song.lrc").write_bytes(data)
    result = LyricsRepository(lrclib_enabled=False).get_lyrics("Artist", "Song", 1000)
    assert [line.text for line in result.lines] == [expected]


@pytest.mark.parametrize("stamp,expected_ms", [
    ("[1:02.00]", 62000), ("[00:10.5]", 10500), ("[100:00.00]", 6000000), ("[01:02.345]", 62345),
])
def test_lrc_timestamp_variants(stamp, expected_ms):
    assert parse_lrc(f"{stamp}Line", "test").lines == [LyricLine(expected_ms, "Line")]


def test_unknown_duration_searches_lrclib_without_saving(lrc_dirs, monkeypatch):
    repo = LyricsRepository()
    urls = []

    def get(url, **kwargs):
        urls.append(url)
        return SimpleNamespace(status_code=200, json=lambda: [{
            "artistName": "Artist", "trackName": "Song", "duration": 180, "syncedLyrics": "[00:01.00]Line",
        }])

    monkeypatch.setattr(repo._session, "get", get)
    assert not repo.get_lyrics("Artist", "Song", 0).is_empty
    assert urls == ["https://lrclib.net/api/search"]
    assert list(lrc_dirs[1].iterdir()) == []

    # A known duration still rejects other versions and saves real matches.
    assert repo._search_lrclib("Artist", "Song", 300)[0].is_empty
    assert not repo._search_lrclib("Artist", "Song", 181)[0].is_empty
    assert [path.name for path in lrc_dirs[1].iterdir()] == ["Artist - Song.lrc"]
    repo.close()


def test_progress_advances_while_duration_is_unknown(app):
    controller = AppController(None, MagicMock(), MagicMock(), default_config())
    controller._last_track_refresh_at = time.monotonic()
    assert controller._estimated_progress_ms(make_track(duration_ms=0, progress_ms=45000)) >= 45000
    assert controller._estimated_progress_ms(make_track(duration_ms=1000, progress_ms=45000)) == 1000


def test_enabling_lrclib_refetches_missing_lyrics(app, lrc_dirs, monkeypatch):
    repo = LyricsRepository(lrclib_enabled=False)
    monkeypatch.setattr(repo, "_load_lrclib", lambda **kwargs: (LyricsData("lrclib", [LyricLine(0, "Found")]), False))
    monkeypatch.setattr(main_module, "save_config", lambda config: None)
    monkeypatch.setattr(main_module, "set_windows_autostart", lambda *args: None)
    config = default_config()
    config.lrclib_enabled = False
    controller = AppController(None, repo, MagicMock(), config)
    coordinator = main_module.SettingsCoordinator(controller.overlay, controller, MagicMock())
    try:
        controller.refresh(make_track())
        wait_until(lambda: controller.snapshot.lyrics.source == "none")
        enabled = default_config()
        enabled.lrclib_enabled = True
        coordinator.save(enabled)
        wait_until(lambda: controller.snapshot.lyrics.source == "lrclib")
    finally:
        controller.shutdown()


# Playback


class SlowClient:
    """Records overlapping use, which the real clients do not support."""

    def __init__(self):
        self.release = threading.Event()
        self.calls = self.active = self.closed = 0
        self.overlapped = False

    def get_current_track(self):
        self.calls += 1
        self.active += 1
        self.overlapped |= self.active > 1
        self.release.wait(5)
        self.active -= 1
        return make_track(track_id=f"call-{self.calls}")

    def close(self):
        self.overlapped |= self.active > 0
        self.closed += 1


def test_pausing_does_not_block_and_client_is_never_shared(app):
    client = SlowClient()
    controller = AppController(client, MagicMock(), MagicMock(), default_config())
    seen = []
    controller.refresh = seen.append
    try:
        controller._start_worker()
        wait_until(lambda: client.calls == 1)
        started = time.perf_counter()
        for _ in range(3):
            controller.pause_polling()
            controller.resume_polling()
        assert time.perf_counter() - started < 0.5
        assert client.calls == 1

        client.release.set()
        wait_until(lambda: seen)
        assert not client.overlapped
        # The interrupted poll belongs to a stopped worker, so its result is dropped.
        assert seen[0].track_id != "call-1"
    finally:
        client.release.set()
        controller.shutdown()
    assert not controller._stopping_workers[-1].is_alive()


def test_late_result_from_replaced_worker_is_ignored(app):
    controller = AppController(None, MagicMock(), MagicMock(), default_config())
    controller.refresh = MagicMock()
    controller.show_error = MagicMock()
    controller.worker = current = object()
    controller._on_worker_refreshed(object(), None)
    controller._on_worker_failed(object(), "old")
    controller.refresh.assert_not_called()
    controller.show_error.assert_not_called()
    controller._on_worker_refreshed(current, None)
    controller.refresh.assert_called_once_with(None)
    controller.worker = None


def test_start_hidden_does_not_poll_until_shown(app, monkeypatch):
    class Client:
        calls = 0

        def get_current_track(self):
            Client.calls += 1
            return None

    monkeypatch.setattr(main_module, "build_playback_client", lambda config: (Client(), None))
    overlay = OverlayWindow()
    overlay.load_config_values(default_config())
    controller = AppController(None, MagicMock(), overlay, default_config())
    manager = CinematicManager(overlay, controller)
    coordinator = main_module.SettingsCoordinator(overlay, controller, manager)
    try:
        overlay.hide_to_tray()
        coordinator.reconnect()
        assert controller.worker is None and Client.calls == 0
        manager.show()
        wait_until(lambda: Client.calls > 0)
    finally:
        controller.shutdown()
        manager.shutdown()
        overlay.allow_exit()
        overlay.close()
        overlay.deleteLater()
        app.processEvents()


@pytest.fixture
def api_client(monkeypatch, tmp_path):
    """A real spotipy client talking to a local server."""
    state = SimpleNamespace(status=200, headers={}, body=b"{}")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(state.status)
            for name, value in state.headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(state.body)))
            self.end_headers()
            self.wfile.write(state.body)

        def log_message(self, *args):
            pass

    monkeypatch.setattr(spotify_client, "TOKEN_CACHE", tmp_path / "token")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = spotify_client.SpotifyApiClient("id", "secret", "http://127.0.0.1:8888/callback")
    client._spotify.prefix = f"http://127.0.0.1:{server.server_port}/"
    client._spotify._auth = "token"
    yield client, state
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("headers,expected", [({"Retry-After": "7"}, 7), ({}, 60)])
def test_rate_limit_follows_retry_after(api_client, headers, expected):
    client, state = api_client
    state.status, state.headers = 429, headers
    with pytest.raises(RuntimeError, match=f"Cooldown {expected} seconds"):
        client.get_current_track()
    assert client._cooldown_seconds_remaining() == expected


def test_server_error_is_transient_and_has_no_cooldown(api_client):
    client, state = api_client
    state.status = 503
    with pytest.raises(spotify_client.TransientPlaybackError):
        client.get_current_track()
    assert client._cooldown_seconds_remaining() == 0


def test_api_local_files_have_distinct_track_ids(api_client):
    client, _ = api_client
    client._spotify = MagicMock()
    client._spotify.current_user_playing_track.side_effect = [
        {"item": {"id": None, "uri": uri, "name": name, "artists": [{"name": "A"}], "album": {}, "duration_ms": 1000},
         "progress_ms": None, "is_playing": True}
        for uri, name in (("spotify:local:a:one", "One"), ("spotify:local:a:two", "Two"), (None, "Three"))
    ]
    tracks = [client.get_current_track() for _ in range(3)]
    assert [track.track_id for track in tracks] == ["spotify:local:a:one", "spotify:local:a:two", "local:A:Three"]
    assert tracks[0].progress_ms == 0


def test_smallest_sharp_cover_is_picked():
    images = [{"url": "large", "width": 640}, {"url": "medium", "width": 300}, {"url": "small", "width": 64}]
    assert spotify_client.pick_cover_url(images) == "medium"
    assert spotify_client.pick_cover_url([{"url": "unknown", "width": None}, {"url": "small", "width": 64}]) == "unknown"
    assert spotify_client.pick_cover_url([]) is None


# Application


def test_cancelled_download_removes_partial_file(tmp_path, monkeypatch):
    cancelled = threading.Event()

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        def iter_content(self, size):
            yield b"first"
            cancelled.set()
            yield b"second"

    monkeypatch.setattr(updater.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(updater.requests, "get", lambda *args, **kwargs: Response())
    with pytest.raises(updater.UpdateError, match="cancelled"):
        updater.download_installer({"name": "setup.exe", "url": "x", "sha256": "0"}, cancelled)
    assert list(tmp_path.iterdir()) == []


def test_only_old_update_folders_are_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(updater.tempfile, "tempdir", str(tmp_path))
    for name in ("lyricfy-update-old", "lyricfy-update-new", "unrelated"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "setup.exe").write_bytes(b"x")
    old = time.time() - 2 * updater.OLD_DOWNLOAD_SECONDS
    for name in ("lyricfy-update-old", "unrelated"):
        os.utime(tmp_path / name, (old, old))
    updater.remove_old_downloads()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["lyricfy-update-new", "unrelated"]


def test_update_results_arrive_on_gui_thread_and_stop_after_shutdown(app, monkeypatch):
    monkeypatch.setattr(updater, "SHUTDOWN_WAIT_SECONDS", 0.1)
    coordinator = updater.UpdateCoordinator(lambda: None)
    results = []

    def callback(result, error):
        results.append((result, error, threading.current_thread() is threading.main_thread()))

    coordinator._run(lambda: "ok", callback)
    wait_until(lambda: results)
    assert results == [("ok", None, True)]

    release = threading.Event()
    coordinator._run(lambda: release.wait(5), callback)
    started = time.perf_counter()
    coordinator.shutdown()
    assert time.perf_counter() - started < 1
    release.set()
    coordinator._thread.join(2)
    app.processEvents()
    assert len(results) == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows named event")
def test_second_instance_activates_the_first(app):
    name = f"Local\\Lyricfy-test-{os.getpid()}"
    first = SingleInstance(name)
    shown = []
    first.activated.connect(lambda: shown.append(True))
    second = SingleInstance(name)
    assert not first.already_running
    assert second.already_running
    # A launch before the first instance is listening must not be lost.
    second.notify_running()
    first.listen()
    wait_until(lambda: len(shown) == 1)
    second.notify_running()
    wait_until(lambda: len(shown) == 2)


def test_downloader_uses_its_own_token_cache():
    import download_spotify_lrc

    assert DOWNLOADER_TOKEN_CACHE != TOKEN_CACHE
    assert download_spotify_lrc.DOWNLOADER_TOKEN_CACHE == DOWNLOADER_TOKEN_CACHE
