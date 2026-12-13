from lyric_overlay.app_controller import AppController
from lyric_overlay.config import default_config
from lyric_overlay.lyrics import LyricsRepository
from lyric_overlay.models import TrackInfo
from PySide6.QtCore import QObject


class OverlayStub:
    def __init__(self):
        self.cover_calls = []

    def set_album_cover(self, data):
        self.cover_calls.append(data)


def _track(track_id="track"):
    return TrackInfo(track_id, "Title", "Artist", "Album", 1000, 0, True)


def _controller():
    controller = AppController.__new__(AppController)
    QObject.__init__(controller)
    controller.config = default_config()
    controller.overlay = OverlayStub()
    controller.snapshot = type("Snapshot", (), {"track": _track()})()
    controller._cover_request_id = 1
    return controller


def test_stale_cover_result_is_ignored():
    controller = _controller()
    controller._apply_fetched_cover("track", b"old", 0)
    assert controller.overlay.cover_calls == []


def test_current_cover_result_is_applied_when_enabled():
    controller = _controller()
    controller.config.show_album_cover = True
    controller._apply_fetched_cover("track", b"new", 1)
    assert controller.overlay.cover_calls == [b"new"]


def test_cover_result_is_ignored_when_disabled():
    controller = _controller()
    controller._apply_fetched_cover("track", b"new", 1)
    assert controller.overlay.cover_calls == []


def test_cover_request_increments_id_and_keeps_loaded_cover_on_none():
    controller = _controller()
    controller.config.show_album_cover = True
    fetches = []
    controller.cover_worker = type("Worker", (), {"fetch": lambda self, track, rid: fetches.append(rid)})()

    controller._request_album_cover(_track())
    first_id = fetches[-1]
    controller._request_album_cover(_track())
    second_id = fetches[-1]
    assert second_id == first_id + 1

    # Stale None from first request is ignored.
    controller._apply_fetched_cover("track", None, first_id)
    assert controller.overlay.cover_calls == []

    # Valid cover applies and marks track loaded.
    controller._apply_fetched_cover("track", b"good", second_id)
    assert controller.overlay.cover_calls == [b"good"]

    # Subsequent None for the already-loaded same track must NOT wipe the cover.
    controller._apply_fetched_cover("track", None, second_id)
    assert controller.overlay.cover_calls == [b"good"]


def test_corrupt_cover_decode_failure_schedules_retry():
    class FailingOverlay(OverlayStub):
        def set_album_cover(self, data):
            self.cover_calls.append(data)
            return False

    controller = _controller()
    controller.overlay = FailingOverlay()
    controller.config.show_album_cover = True
    controller._cover_retry_due_at = 0.0
    controller._apply_fetched_cover("track", b"corrupt", 1)
    assert controller._cover_retry_due_at > 0.0
    assert getattr(controller, "_cover_loaded_track_id", None) is None


def test_playback_worker_treats_transient_playback_error_as_transient():
    from lyric_overlay.app_controller import PlaybackWorker
    from lyric_overlay.spotify_client import TransientPlaybackError

    worker = PlaybackWorker(None, 1000)
    assert worker._is_transient_error(TransientPlaybackError("timeout"))


def test_refresh_re_fetches_when_cover_bytes_change_mid_track():
    from dataclasses import replace
    from lyric_overlay.app_controller import PlaybackSnapshot
    from lyric_overlay.lyrics import LyricsRepository
    from lyric_overlay.models import LyricsData
    from lyric_overlay.overlay import OverlayWindow, create_application

    app = create_application()
    window = OverlayWindow()
    config = default_config()
    config.show_album_cover = True
    controller = AppController(None, LyricsRepository(lrclib_enabled=False), window, config)
    fetched = []
    controller.cover_worker.fetch = lambda track, rid: fetched.append((track.cover_data, rid))
    try:
        track_old = TrackInfo("song", "Song", "Artist", "Album", 1000, 0, True, cover_data=b"old-cover")
        controller.snapshot = PlaybackSnapshot(track_old, LyricsData("local", []))
        controller._cover_retry_due_at = 0.0

        # Updated cover bytes on the same track must trigger a fresh cover fetch even when retry timer is 0.
        track_new = replace(track_old, cover_data=b"new-cover")
        controller.refresh(track_new)
        assert len(fetched) == 1
        assert fetched[0][0] == b"new-cover"
    finally:
        controller.shutdown()
        window.allow_exit()
        window.close()
        window.deleteLater()
        app.processEvents()
