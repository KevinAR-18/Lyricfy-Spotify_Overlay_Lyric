from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, Property, QSize, Qt, Signal, Slot
from PySide6.QtGui import QColor, QImage, QImageReader

from .preferences import normalize_options


class CinematicBridge(QObject):
    optionsChanged = Signal()
    frameChanged = Signal()
    artworkChanged = Signal()
    settingsRequested = Signal()
    hideRequested = Signal()
    classicRequested = Signal()
    fullscreenRequested = Signal()
    homeRequested = Signal()

    _MAX_ARTWORK_DIM = 104

    def __init__(self, options: dict, parent=None):
        super().__init__(parent)
        self._options = normalize_options(options)
        self._frame = {
            "track": "",
            "title": "Lyricfy",
            "artist": "Open Spotify to start",
            "playing": False,
            "index": -1,
            "rows": [],
            "duration": 400,
            "sequential": False,
            "message": "Waiting for playback",
        }
        self._artwork = ""
        self._artwork_image = QImage()
        self._artwork_seq = 0
        self._image_sink: Callable[[QImage], None] | None = None
        self._album_color = "#46304F"
        self._signature = None
        self._progress: int | None = None
        self._progress_at = 0.0

    def set_image_sink(self, sink: Callable[[QImage], None] | None) -> None:
        self._image_sink = sink
        if sink is not None:
            sink(self._artwork_image)

    def artwork_image(self) -> QImage:
        return self._artwork_image

    @Property("QVariantMap", notify=optionsChanged)
    def options(self):
        return self._options

    @Property("QVariantMap", notify=frameChanged)
    def frame(self):
        return self._frame

    @Property(str, notify=artworkChanged)
    def artwork(self):
        return self._artwork

    @Property(str, notify=artworkChanged)
    def albumColor(self):
        return self._album_color

    def set_options(self, options: dict):
        self._options = normalize_options(options)
        self.optionsChanged.emit()

    def set_frame(self, frame: dict):
        now = time.monotonic()
        progress = frame.get("progress", 0)
        if self._progress is None:
            discontinuity = False
        else:
            expected = self._progress
            if self._frame.get("playing") and self._progress_at > 0.0:
                expected += max(0, int((now - self._progress_at) * 1000))
            discontinuity = progress < self._progress - 200 or progress > expected + 1500
        self._progress = progress
        self._progress_at = now
        signature = (
            frame["track"],
            frame["index"],
            frame["playing"],
            frame["title"],
            frame["artist"],
            frame["message"],
            tuple((r["index"], r["text"]) for r in frame["rows"]),
        )
        if signature == self._signature and not discontinuity:
            return
        sequential = (
            self._frame["track"] == frame["track"]
            and frame["index"] == self._frame["index"] + 1
            and not discontinuity
        )
        if self._frame["track"] != frame["track"]:
            self.set_artwork(None)
        self._frame = dict(
            frame,
            sequential=sequential,
            duration=max(80, min(self._options["duration"], frame.get("remaining", 1000) * 0.7)),
        )
        self._signature = signature
        self.frameChanged.emit()

    def set_artwork(self, data: bytes | None):
        self._artwork = ""
        self._artwork_image = QImage()
        self._album_color = "#46304F"
        if data:
            buffer = QBuffer()
            buffer.setData(QByteArray(data))
            buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            reader = QImageReader(buffer)
            reader.setAutoTransform(True)
            size = reader.size()
            if size.isValid() and max(size.width(), size.height()) > self._MAX_ARTWORK_DIM:
                reader.setScaledSize(
                    size.scaled(
                        QSize(self._MAX_ARTWORK_DIM, self._MAX_ARTWORK_DIM),
                        Qt.AspectRatioMode.KeepAspectRatio,
                    )
                )
            image = reader.read()
            buffer.close()
            if not image.isNull():
                self._artwork_image = image
                self._artwork_seq += 1
                self._artwork = f"image://cover/{self._artwork_seq}"
                sample = image.scaled(1, 1).pixelColor(0, 0)
                hue = max(0.0, sample.hsvHueF())
                self._album_color = QColor.fromHsvF(hue, max(0.25, sample.hsvSaturationF()), 0.32).name()
        if self._image_sink is not None:
            self._image_sink(self._artwork_image)
        self.artworkChanged.emit()

    @Slot(str)
    def command(self, action: str):
        signals = {
            "settings": self.settingsRequested,
            "hide": self.hideRequested,
            "classic": self.classicRequested,
            "fullscreen": self.fullscreenRequested,
            "home": self.homeRequested,
        }
        if action in signals:
            signals[action].emit()
