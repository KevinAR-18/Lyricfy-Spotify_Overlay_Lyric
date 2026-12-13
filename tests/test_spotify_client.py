import asyncio

from winsdk.windows.storage.streams import DataWriter, InMemoryRandomAccessStream, RandomAccessStreamReference

from lyric_overlay.spotify_client import WindowsMediaSpotifyClient, stable_windows_track_id


class TestStableWindowsTrackId:
    def test_normalizes_case_and_whitespace(self):
        a = stable_windows_track_id("Spotify.exe", "  Cold Play ", "Yellow", 267000)
        b = stable_windows_track_id("Spotify.exe", "cold play", "yellow", 267000)
        assert a == b

    def test_duration_rounded_to_seconds(self):
        a = stable_windows_track_id("Spotify.exe", "A", "B", 267400)
        b = stable_windows_track_id("Spotify.exe", "A", "B", 267000)
        assert a == b

    def test_duration_rounds_up(self):
        track_id = stable_windows_track_id("app", "a", "b", 1600)
        assert track_id.endswith(":2")

    def test_zero_duration(self):
        track_id = stable_windows_track_id("app", "a", "b", 0)
        assert track_id.endswith(":0")

    def test_different_titles_differ(self):
        a = stable_windows_track_id("app", "artist", "title1", 1000)
        b = stable_windows_track_id("app", "artist", "title2", 1000)
        assert a != b

    def test_format_structure(self):
        track_id = stable_windows_track_id("Spotify.exe", "Coldplay", "Yellow", 267000)
        assert track_id == "Spotify.exe:coldplay:yellow:267"


def test_windows_thumbnail_stream_is_read_as_bytes():
    async def read_thumbnail():
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream.get_output_stream_at(0))
        writer.write_bytes(b"cover-data")
        await writer.store_async()
        writer.detach_stream()
        writer.close()
        thumbnail = RandomAccessStreamReference.create_from_stream(stream)
        return await WindowsMediaSpotifyClient._read_thumbnail_bytes(thumbnail)

    assert asyncio.run(read_thumbnail()) == b"cover-data"


def test_windows_thumbnail_reads_multi_chunk_and_rejects_truncated(monkeypatch):
    class ChunkedReader:
        def __init__(self, chunks):
            self._chunks = list(chunks)
            self._pending = b""

        async def load_async(self, count):
            if not self._chunks:
                self._pending = b""
                return 0
            self._pending = self._chunks.pop(0)
            return len(self._pending)

        def read_bytes(self, buf):
            buf[:] = self._pending

        def close(self):
            pass

    class FakeStream:
        def __init__(self, size):
            self.size = size

        def get_input_stream_at(self, offset):
            return object()

        def close(self):
            pass

    class FakeThumb:
        def __init__(self, size):
            self._size = size

        async def open_read_async(self):
            return FakeStream(self._size)

    monkeypatch.setattr(WindowsMediaSpotifyClient, "_data_reader_class", lambda _: ChunkedReader([b"abc", b"defg"]))
    assert asyncio.run(WindowsMediaSpotifyClient._read_thumbnail_bytes(FakeThumb(7))) == b"abcdefg"

    monkeypatch.setattr(WindowsMediaSpotifyClient, "_data_reader_class", lambda _: ChunkedReader([b"abc"]))
    assert asyncio.run(WindowsMediaSpotifyClient._read_thumbnail_bytes(FakeThumb(7))) is None


def test_windows_transient_timeout_raises_transient_error(monkeypatch):
    import pytest
    from lyric_overlay.spotify_client import TransientPlaybackError

    client = WindowsMediaSpotifyClient()

    async def stall():
        raise asyncio.TimeoutError()

    monkeypatch.setattr(client, "_get_current_track_async", stall)
    try:
        with pytest.raises(TransientPlaybackError):
            client.get_current_track()
    finally:
        client.close()


def test_windows_duration_jitter_keeps_track_id_stable(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    client = WindowsMediaSpotifyClient()
    client.set_artwork_enabled(False)
    media = SimpleNamespace(title="Calico Christmas", artist="Lana Del Rey", album_title="Single", thumbnail=None)
    end_seconds = [200.0]

    async def properties():
        return media

    session = SimpleNamespace(
        source_app_user_model_id="Spotify.exe",
        try_get_media_properties_async=properties,
        get_timeline_properties=lambda: SimpleNamespace(
            position=timedelta(seconds=10),
            start_time=timedelta(0),
            end_time=timedelta(seconds=end_seconds[0]),
            last_updated_time=datetime.now(timezone.utc),
        ),
        get_playback_info=lambda: SimpleNamespace(playback_status=client._playback_status.PLAYING),
    )

    class Manager:
        @staticmethod
        async def request_async():
            return SimpleNamespace(get_current_session=lambda: session, get_sessions=lambda: [session])

    client._manager_class = Manager
    try:
        first = client.get_current_track()
        assert first is not None and first.duration_ms == 200000
        # Brief 0 duration or +/-1s jitter mid-song must keep the exact same track_id.
        end_seconds[0] = 0.0
        second = client.get_current_track()
        assert second is not None and second.track_id == first.track_id
        end_seconds[0] = 201.0
        third = client.get_current_track()
        assert third is not None and third.track_id == first.track_id
    finally:
        client.close()


def test_windows_stale_thumbnail_rejected_on_album_change_and_verified_on_same_album(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    import time

    client = WindowsMediaSpotifyClient()
    media = SimpleNamespace(title="Track A", artist="Artist", album_title="Album A", thumbnail=object())
    thumb_bytes = [b"\x89PNG\r\n\x1a\nAAAA"]

    async def properties():
        return media

    async def read_thumb(_):
        return thumb_bytes[0]

    session = SimpleNamespace(
        source_app_user_model_id="Spotify.exe",
        try_get_media_properties_async=properties,
        get_timeline_properties=lambda: SimpleNamespace(
            position=timedelta(seconds=5),
            start_time=timedelta(0),
            end_time=timedelta(seconds=180),
            last_updated_time=datetime.now(timezone.utc),
        ),
        get_playback_info=lambda: SimpleNamespace(playback_status=client._playback_status.PLAYING),
    )

    class Manager:
        @staticmethod
        async def request_async():
            return SimpleNamespace(get_current_session=lambda: session, get_sessions=lambda: [session])

    client._manager_class = Manager
    monkeypatch.setattr(client, "_read_thumbnail_bytes", read_thumb)
    try:
        t1 = client.get_current_track()
        assert t1 is not None and t1.cover_data == b"\x89PNG\r\n\x1a\nAAAA"

        # Switch to Album B while SMTC still serves Track A's thumbnail -> rejected as stale!
        media.title = "Track B"
        media.album_title = "Album B"
        t2_stale = client.get_current_track()
        assert t2_stale is not None and t2_stale.cover_data is None

        # Once retry window passes and SMTC serves Album B's real thumbnail -> accepted!
        client._cover_retry_at[t2_stale.track_id] = time.monotonic() - 1.0
        thumb_bytes[0] = b"\x89PNG\r\n\x1a\nBBBB"
        t2_real = client.get_current_track()
        assert t2_real is not None and t2_real.cover_data == b"\x89PNG\r\n\x1a\nBBBB"

        # Switch to Track C with empty album metadata while SMTC still serves Track B's thumbnail:
        # shown tentatively, then replaced once SMTC finishes updating!
        media.title = "Track C"
        media.album_title = ""
        t3_tentative = client.get_current_track()
        assert t3_tentative is not None and t3_tentative.cover_data == b"\x89PNG\r\n\x1a\nBBBB"
        assert client._pending_cover is not None

        track_id, pdata, pdigest, _, checks = client._pending_cover
        client._pending_cover = (track_id, pdata, pdigest, time.monotonic() - 1.0, checks)
        thumb_bytes[0] = b"\x89PNG\r\n\x1a\nCCCC"
        t3_updated = client.get_current_track()
        assert t3_updated is not None and t3_updated.cover_data == b"\x89PNG\r\n\x1a\nCCCC"
        assert client._pending_cover is None
    finally:
        client.close()
