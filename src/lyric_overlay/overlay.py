from __future__ import annotations

import sys
import time
from copy import deepcopy
from dataclasses import replace
from urllib.parse import urlparse

from .animated_lyric import AnimatedLyricLabel, LyricTransitionLayer
from .font_combobox import CompactFontComboBox

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QObject, QEvent, QEasingCurve, QPoint, QRect, QRectF, QSignalBlocker, QSize, QPropertyAnimation, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImageReader, QPainter, QPainterPath, QPen, QPixmap, QKeySequence, QShortcut
from shiboken6 import isValid
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFontComboBox,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QLayout,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .config import (
    ALWAYS_TRACK_INFO_MODE,
    ALWAYS_FLOATING_COVER_MODE,
    CARD_DISPLAY_STYLE,
    CURRENT_NEXT_LYRIC_LINES,
    CUSTOM_DISPLAY_PRESET,
    FLOATING_DISPLAY_STYLE,
    HOVER_FLOATING_COVER_MODE,
    NEVER_TRACK_INFO_MODE,
    SINGLE_LYRIC_LINES,
    SPOTIFY_API_PLAYBACK_SOURCE,
    TRACK_CHANGE_INFO_MODE,
    AppConfig,
    WINDOWS_PLAYBACK_SOURCE,
    default_config,
    display_preset_for,
    display_preset_values,
)
from .models import TrackInfo
from .placement import dock_geometry
from .settings_theme import PALETTES, normalize_theme, settings_stylesheet


def shortcuts_guide_lines() -> list[tuple[str, str]]:
    return [
        ("Ctrl+R", "Reload playback"),
        ("Shift+H", "Snap overlay home"),
        ("Shift+C", "Toggle lyric color"),
        ("Shift+S", "Open or close settings"),
        ("Shift+F", "Hide overlay to tray"),
    ]


def shortcuts_guide_text() -> str:
    return "\n".join(f"{shortcut}  {description}" for shortcut, description in shortcuts_guide_lines())


if sys.platform.startswith("win"):
    import ctypes as _ctypes
    from ctypes import wintypes as _wintypes

    _WIN32_USER32 = _ctypes.windll.user32
    _WIN32_DWMAPI = _ctypes.windll.dwmapi
    _GET_WINDOW_LONG = getattr(_WIN32_USER32, "GetWindowLongPtrW", _WIN32_USER32.GetWindowLongW)
    _SET_WINDOW_LONG = getattr(_WIN32_USER32, "SetWindowLongPtrW", _WIN32_USER32.SetWindowLongW)
    _GET_WINDOW_LONG.argtypes = [_wintypes.HWND, _ctypes.c_int]
    _GET_WINDOW_LONG.restype = _ctypes.c_ssize_t
    _SET_WINDOW_LONG.argtypes = [_wintypes.HWND, _ctypes.c_int, _ctypes.c_ssize_t]
    _SET_WINDOW_LONG.restype = _ctypes.c_ssize_t
    _WIN32_USER32.SetWindowPos.argtypes = [
        _wintypes.HWND,
        _wintypes.HWND,
        _ctypes.c_int,
        _ctypes.c_int,
        _ctypes.c_int,
        _ctypes.c_int,
        _wintypes.UINT,
    ]
    _WIN32_USER32.SetWindowPos.restype = _wintypes.BOOL
    _WIN32_USER32.GetWindow.argtypes = [_wintypes.HWND, _wintypes.UINT]
    _WIN32_USER32.GetWindow.restype = _wintypes.HWND
    _WIN32_USER32.IsWindowVisible.argtypes = [_wintypes.HWND]
    _WIN32_USER32.IsWindowVisible.restype = _wintypes.BOOL
    _HWND_TOPMOST = _wintypes.HWND(-1)
    _GW_HWNDPREV = 3
    _GWL_STYLE = -16
    _GWL_EXSTYLE = -20
    _WS_EX_TOPMOST = 0x00000008
else:
    _ctypes = None
    _wintypes = None
    _WIN32_USER32 = None
    _WIN32_DWMAPI = None
    _GET_WINDOW_LONG = None
    _SET_WINDOW_LONG = None
    _HWND_TOPMOST = None
    _GW_HWNDPREV = 3
    _GWL_STYLE = -16
    _GWL_EXSTYLE = -20
    _WS_EX_TOPMOST = 0x00000008


def suppress_windows_native_frame(widget: QWidget) -> None:
    if _WIN32_USER32 is None or _WIN32_DWMAPI is None or _ctypes is None or _wintypes is None:
        return

    try:
        hwnd = _wintypes.HWND(int(widget.winId()))

        ws_caption = 0x00C00000
        ws_thickframe = 0x00040000
        ws_border = 0x00800000
        ws_dlgframe = 0x00400000
        ws_ex_dlgmodalframe = 0x00000001
        ws_ex_clientedge = 0x00000200
        ws_ex_staticedge = 0x00020000
        ws_ex_windowedge = 0x00000100
        ws_ex_appwindow = 0x00040000
        ws_ex_toolwindow = 0x00000080
        swp_nosize = 0x0001
        swp_nomove = 0x0002
        swp_nozorder = 0x0004
        swp_noactivate = 0x0010
        swp_framechanged = 0x0020

        style = _GET_WINDOW_LONG(hwnd, _GWL_STYLE)
        style &= ~(ws_caption | ws_thickframe | ws_border | ws_dlgframe)
        _SET_WINDOW_LONG(hwnd, _GWL_STYLE, style)

        exstyle = _GET_WINDOW_LONG(hwnd, _GWL_EXSTYLE)
        exstyle &= ~(ws_ex_dlgmodalframe | ws_ex_clientedge | ws_ex_staticedge | ws_ex_windowedge)
        exstyle &= ~ws_ex_appwindow
        exstyle |= ws_ex_toolwindow
        _SET_WINDOW_LONG(hwnd, _GWL_EXSTYLE, exstyle)

        _WIN32_USER32.SetWindowPos(
            hwnd,
            None,
            0,
            0,
            0,
            0,
            swp_nomove | swp_nosize | swp_nozorder | swp_noactivate | swp_framechanged,
        )

        ncrendering_disabled = _ctypes.c_int(1)
        _WIN32_DWMAPI.DwmSetWindowAttribute(
            hwnd,
            2,  # DWMWA_NCRENDERING_POLICY
            _ctypes.byref(ncrendering_disabled),
            _ctypes.sizeof(ncrendering_disabled),
        )
        color_none = _ctypes.c_uint(0xFFFFFFFE)
        _WIN32_DWMAPI.DwmSetWindowAttribute(
            hwnd,
            34,  # DWMWA_BORDER_COLOR
            _ctypes.byref(color_none),
            _ctypes.sizeof(color_none),
        )
        corner_preference_do_not_round = _ctypes.c_int(1)
        _WIN32_DWMAPI.DwmSetWindowAttribute(
            hwnd,
            33,  # DWMWA_WINDOW_CORNER_PREFERENCE
            _ctypes.byref(corner_preference_do_not_round),
            _ctypes.sizeof(corner_preference_do_not_round),
        )
    except (AttributeError, OSError, ValueError):
        return


def _needs_topmost_reassert(hwnd) -> bool:
    exstyle = _GET_WINDOW_LONG(hwnd, _GWL_EXSTYLE)
    if not (exstyle & _WS_EX_TOPMOST):
        return True
    prev = _WIN32_USER32.GetWindow(hwnd, _GW_HWNDPREV)
    while prev:
        if _WIN32_USER32.IsWindowVisible(prev):
            return True
        prev = _WIN32_USER32.GetWindow(prev, _GW_HWNDPREV)
    return False


def force_windows_topmost(widget: QWidget, *, only_if_needed: bool = False) -> None:
    if _WIN32_USER32 is None or _wintypes is None:
        return

    try:
        hwnd = _wintypes.HWND(int(widget.winId()))
        if only_if_needed and not _needs_topmost_reassert(hwnd):
            return
        swp_nosize = 0x0001
        swp_nomove = 0x0002
        swp_noactivate = 0x0010
        swp_showwindow = 0x0040
        _WIN32_USER32.SetWindowPos(
            hwnd,
            _HWND_TOPMOST,
            0,
            0,
            0,
            0,
            swp_nomove | swp_nosize | swp_noactivate | swp_showwindow,
        )
    except (AttributeError, OSError, ValueError):
        return


class _PopupTopmostFilter(QObject):
    def __init__(self, overlay: QWidget) -> None:
        super().__init__(overlay)
        self._overlay = overlay

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if not isValid(self._overlay):
            return False
        if event.type() == QEvent.Type.Show:
            self._overlay._topmost_timer.stop()
        elif event.type() == QEvent.Type.Hide:
            if self._overlay.isVisible() and not self._overlay._hide_requested:
                self._overlay._topmost_timer.start()
                force_windows_topmost(self._overlay)
        return False


class OverlayWindow(QWidget):
    save_requested = Signal(object)
    reconnect_requested = Signal()
    lyric_color_toggle_requested = Signal(object)
    clear_lyrics_cache_requested = Signal()
    overlay_hidden = Signal()
    overlay_shown = Signal()
    cinematic_preview_requested = Signal(object)
    settings_closed = Signal()
    hide_requested = Signal()

    _DEFAULT_LYRIC_COLOR = "#F4F4F4"
    _HEADER_VISIBLE_DURATION_SECONDS = 7.0
    _NO_LYRICS_NOTICE_SECONDS = 4.0
    _COMPACT_MIN_HEIGHT = 60
    _COMPACT_WINDOW_WIDTH = 620
    _ALBUM_COVER_SIZE = 48
    _PAUSE_BADGE_TEXT = "⏸ Paused"
    _PAUSE_BADGE_GAP = 2
    _DRAG_START_DISTANCE = 3
    _MIN_VISIBLE_DRAG_WIDTH = 40

    def __init__(self) -> None:
        super().__init__()
        self._loading_settings = False
        self._settings_theme = "midnight"
        self._saved_config = default_config()
        self._compact_saved_position = None
        self._panel_animating = False
        self._drag_press_global: QPoint | None = None
        self._drag_start_window_pos: QPoint | None = None
        self._dragging = False
        self._layout_refresh_pending = False
        self._initial_positioned = False
        self._dock_initializing = True
        self._expanded = False
        self._snap_pos = None
        self._user_positioned = False
        self._allow_exit = False
        self._hide_requested = False
        self._track_text = "Spotify is not playing"
        self._artist_text = ""
        self._current_line_text = ""
        self._next_line_text = ""
        self._status_text = ""
        self._playback_paused = False
        self._lyrics_available = False
        self._header_visible_until = 0.0
        self._no_lyrics_notice_until = 0.0
        self._overlay_bg_color = "#0A0A0AEB"
        self._overlay_corner_radius = 30
        self._overlay_text_color = "#F4F4F4"
        self._lyric_text_color = "#F4F4F4"
        self._lyric_glow_color = "#66CCFFFF"
        self._lyric_toggle_color = "#1A1A1A"
        self._last_non_toggle_lyric_color = self._lyric_text_color
        self._lyric_font_family = "Segoe UI"
        self._lyric_font_size = 11
        self._text_alignment = "left"
        self._display_style = CARD_DISPLAY_STYLE
        self._placement = "free"
        self._placement_screen = ""
        self._taskbar_manual = False
        self._taskbar_width = 620
        self._taskbar_left = 5
        self._taskbar_bottom = 5
        self._taskbar_area = None
        self._taskbar_detection_key = None
        self._taskbar_detection_time = 0.0
        self._taskbar_candidate = None
        self._lyric_lines = SINGLE_LYRIC_LINES
        self._track_info_mode = TRACK_CHANGE_INFO_MODE
        self._show_album_cover = False
        self._floating_cover_mode = ALWAYS_FLOATING_COVER_MODE
        self._track_info_gap_px = 4
        self._album_cover_source: QPixmap | None = None
        self._rounded_cover_cache: tuple[int, int, QPixmap] | None = None
        self._cover_ui_state = None
        self._applied_overlay_style_key = None
        self._applied_settings_theme = None
        self._applied_glow_color = None
        self._applied_text_pref_key = None
        self._preview_theme_key = None
        self._playback_source = WINDOWS_PLAYBACK_SOURCE
        self._show_settings_button = True
        self._show_hide_button = True
        self._hover_buttons_enabled = False
        self._mouse_over_overlay = False
        self._last_window_size: tuple[int, int] | None = None
        self._last_screen = None
        self._screen_signal_connected = False
        self._popup_filters: list[_PopupTopmostFilter] = []
        self._guarded_popups: set[int] = set()
        self._resize_animation = QPropertyAnimation(self, b"geometry", self)
        self._resize_animation.setDuration(180)
        self._resize_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._resize_animation.valueChanged.connect(self._panel_animation_frame)
        self._resize_animation.finished.connect(self._finish_panel_animation)
        self._dock_animation = QPropertyAnimation(self, b"geometry", self)
        self._dock_animation.setDuration(180)
        self._dock_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._topmost_timer = QTimer(self)
        self._topmost_timer.setInterval(500)
        self._topmost_timer.timeout.connect(self._keep_topmost_above_shell)
        self._transient_refresh_timer = QTimer(self)
        self._transient_refresh_timer.setSingleShot(True)
        self._transient_refresh_timer.timeout.connect(self._refresh_timed_overlay_state)
        self._placement_timer = QTimer(self)
        self._placement_timer.setInterval(1000)
        self._placement_timer.timeout.connect(self._refresh_placement)
        self._build_ui()
        self._settings_shortcut = QShortcut(QKeySequence("Shift+S"), self)
        self._settings_shortcut.activated.connect(self.toggle_settings)
        self._hide_shortcut = QShortcut(QKeySequence("Shift+F"), self)
        self._hide_shortcut.activated.connect(self.request_close)

    def _build_ui(self) -> None:
        self.setWindowTitle("Lyricfy")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(620, self._COMPACT_MIN_HEIGHT)
        self.resize(620, self._COMPACT_MIN_HEIGHT)

        root = QWidget(self)
        root.setObjectName("card")
        self._card_widget = root

        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(root)

        card_layout = QVBoxLayout(root)
        card_layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        card_layout.setContentsMargins(16, 12, 16, 12)
        card_layout.setSpacing(6)

        self._header_layout = QHBoxLayout()
        self._header_layout.setSpacing(8)

        self.settings_button = QToolButton()
        self.settings_button.setText("...")
        self.settings_button.setToolTip("Settings")
        self.settings_button.clicked.connect(self.toggle_settings)

        self.close_button = QToolButton()
        self.close_button.setText("-")
        self.close_button.setToolTip("Hide Overlay")
        self.close_button.clicked.connect(self.request_close)

        self.compact_label = AnimatedLyricLabel("Spotify is not playing")
        self.compact_label.setObjectName("compactLyric")
        self.compact_label.setFont(QFont("Segoe UI Semibold", 11))
        self.compact_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.compact_label.setMinimumWidth(500)
        self.compact_label.setWordWrap(True)

        self._header_layout.addWidget(self.compact_label, 1)
        self._header_layout.addWidget(self.settings_button)
        self._header_layout.addWidget(self.close_button)

        self.track_title_label = QLabel("")
        self.track_title_label.setObjectName("trackMeta")
        self.track_title_label.setFont(QFont("Segoe UI", 8))
        self.track_title_label.setWordWrap(False)
        self.track_title_label.hide()

        self.status_label = QLabel("")
        self.status_label.setFont(QFont("Segoe UI", 9))
        self.status_label.setWordWrap(True)
        self.status_label.hide()

        self.settings_panel = QWidget()
        settings_layout = QVBoxLayout(self.settings_panel)
        settings_layout.setContentsMargins(0, 4, 0, 0)
        settings_layout.setSpacing(10)

        self._settings_built = False
        self.settings_feedback = QLabel("", self.settings_panel)
        self.playback_status = QLabel("Waiting for playback", self.settings_panel)
        self.settings_panel.hide()
        self._build_compact_content(card_layout)

    def ensure_settings(self) -> None:
        """Build the reusable form on first use, not on Classic startup."""
        if self._settings_built:
            return
        self._settings_built = True
        self.client_id_input = self._create_input("Enter Spotify Client ID")
        self.client_secret_input = self._create_input("Enter Spotify Client Secret")
        self.client_secret_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.redirect_uri_input = self._create_input("Enter Redirect URI")
        self.lyric_offset_input = self._create_input("Default: 0")
        self.text_alignment_input = QComboBox()
        self.text_alignment_input.addItem("Left", "left")
        self.text_alignment_input.addItem("Center", "center")
        self.text_alignment_input.addItem("Right", "right")
        self.display_preset_input = QComboBox()
        self.display_preset_input.addItem("Card Default", "card_default")
        self.display_preset_input.addItem("Floating Minimal", "floating_minimal")
        self.display_preset_input.addItem("Floating Context", "floating_context")
        self.display_preset_input.addItem("Custom", CUSTOM_DISPLAY_PRESET)
        self.display_style_input = QComboBox()
        self.display_style_input.addItem("Card", CARD_DISPLAY_STYLE)
        self.display_style_input.addItem("Floating Text", FLOATING_DISPLAY_STYLE)
        self.placement_input = QComboBox()
        self.placement_input.addItem("Free Floating", "free")
        self.placement_input.addItem("Top Dock", "top")
        self.placement_input.addItem("Taskbar Left (inside taskbar)", "taskbar_left")
        self.placement_screen_input = QComboBox()
        self._refresh_placement_screen_options(self._placement_screen)
        self.lyric_lines_input = QComboBox()
        self.lyric_lines_input.addItem("Single Line", SINGLE_LYRIC_LINES)
        self.lyric_lines_input.addItem("Current + Next", CURRENT_NEXT_LYRIC_LINES)
        self.track_info_mode_input = QComboBox()
        self.track_info_mode_input.addItem("On Track Change", TRACK_CHANGE_INFO_MODE)
        self.track_info_mode_input.addItem("Always", ALWAYS_TRACK_INFO_MODE)
        self.track_info_mode_input.addItem("Never", NEVER_TRACK_INFO_MODE)
        self.startup_visibility_input = QComboBox()
        self.startup_visibility_input.addItem("Show Overlay", False)
        self.startup_visibility_input.addItem("Start Hidden", True)
        self.font_family_input = CompactFontComboBox()
        self.font_size_input = QSpinBox()
        self.font_size_input.setRange(8, 48)
        self.font_size_input.setSingleStep(1)
        self.overlay_color_input = self._create_input("Example: #0A0A0AEB")
        self.text_color_input = self._create_input("Example: #F4F4F4")
        self.lyric_color_input = self._create_input("Example: #F4F4F4")
        self.glow_color_input = self._create_input("Example: #66CCFFFF")
        self.toggle_color_input = self._create_input("Example: #1A1A1A")
        self.auto_save_lrc_checkbox = QCheckBox("Save fetched lyrics as local .lrc cache")
        self.show_album_cover_checkbox = QCheckBox("Show album cover")
        self.show_album_cover_checkbox.setToolTip(
            "Show artwork when available. Floating visibility can be configured below."
        )
        self.floating_cover_mode_input = QComboBox()
        self.floating_cover_mode_input.addItem("Always Visible", ALWAYS_FLOATING_COVER_MODE)
        self.floating_cover_mode_input.addItem("On Hover", HOVER_FLOATING_COVER_MODE)
        self.track_info_gap_input = QSpinBox()
        self.track_info_gap_input.setRange(0, 24)
        self.track_info_gap_input.setSingleStep(1)
        self.track_info_gap_input.setSuffix(" px")
        self.track_info_gap_input.setToolTip(
            "Vertical spacing before the title and artist."
        )
        self.overlay_corner_radius_input = QSpinBox()
        self.overlay_corner_radius_input.setRange(0, 40)
        self.overlay_corner_radius_input.setSingleStep(1)
        self.overlay_corner_radius_input.setSuffix(" px")
        self.overlay_corner_radius_input.setToolTip(
            "0 creates square corners. Higher values make the overlay more rounded."
        )
        self.hover_buttons_checkbox = QCheckBox("Card controls on hover")
        self.hover_buttons_checkbox.setToolTip(
            "Floating presets always show Settings and Hide controls on hover."
        )
        self.autostart_checkbox = QCheckBox("Auto start when Windows starts")
        self.shortcuts_label = QLabel(shortcuts_guide_text())
        self.shortcuts_label.setObjectName("shortcutsGuide")
        self.shortcuts_label.setWordWrap(True)

        for combo_box in (
            self.text_alignment_input,
            self.display_preset_input,
            self.display_style_input,
            self.lyric_lines_input,
            self.track_info_mode_input,
            self.startup_visibility_input,
            self.font_family_input,
        ):
            self._install_popup_topmost_guard(combo_box)

        self.save_button = QPushButton("Save")
        self.save_button.clicked.connect(self.save_and_close_settings)

        self.reconnect_button = QPushButton("Reload Playback")
        self.reconnect_button.clicked.connect(self.trigger_reconnect_shortcut)

        self.clear_cache_button = QPushButton("Clear Downloaded Lyrics")
        self.clear_cache_button.clicked.connect(self.confirm_clear_downloaded_lyrics)

        self.reset_defaults_button = QPushButton("Reset Default")
        self.reset_defaults_button.clicked.connect(self.confirm_reset_default_settings)

        self.close_settings_button = QPushButton("Close Settings")
        self.close_settings_button.clicked.connect(self.close_settings_panel)

        from .settings_panel import build_settings_panel
        build_settings_panel(self)
        self.settings_panel.setMaximumHeight(0)
        self.settings_panel.hide()

        self.display_preset_input.currentIndexChanged.connect(self._apply_selected_display_preset)
        self.display_style_input.currentIndexChanged.connect(self._sync_custom_display_preset)
        self.lyric_lines_input.currentIndexChanged.connect(self._sync_custom_display_preset)
        self.track_info_mode_input.currentIndexChanged.connect(self._sync_custom_display_preset)
        self.hover_buttons_checkbox.toggled.connect(self._preview_card_hover_controls)
        self.track_info_gap_input.valueChanged.connect(self._preview_track_info_gap)
        self.overlay_corner_radius_input.valueChanged.connect(self._preview_overlay_corner_radius)
        self.load_config_values(self._saved_config)

    def _build_compact_content(self, card_layout) -> None:
        self.album_cover_label = QLabel("")
        self.album_cover_label.setFixedSize(self._ALBUM_COVER_SIZE, self._ALBUM_COVER_SIZE)
        self.album_cover_label.hide()
        self._compact_text_widget = QWidget()
        self._compact_text_layout = QVBoxLayout(self._compact_text_widget)
        self._compact_text_layout.setContentsMargins(0, 0, 0, 0)
        self._compact_text_layout.setSpacing(0)
        self._pause_badge = QLabel(self._PAUSE_BADGE_TEXT)
        self._pause_badge.setIndent(0)
        self._pause_badge.setFont(QFont("Segoe UI Semibold", 9))
        self._pause_badge.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._pause_badge.setObjectName("taskbarPauseBadge")
        self._pause_badge.setAccessibleName("Playback paused")
        self._pause_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._pause_badge.hide()
        self._pause_badge_row = QVBoxLayout()
        self._pause_badge_row.setContentsMargins(0, 0, 0, 0)
        self._pause_badge_row.addWidget(self._pause_badge, 0, Qt.AlignmentFlag.AlignLeft)
        self._compact_text_layout.addLayout(self._pause_badge_row)
        self._compact_text_layout.addLayout(self._header_layout)
        self.next_line_label = AnimatedLyricLabel("")
        self.next_line_label.setObjectName("nextLyric")
        self.next_line_label.setWordWrap(True)
        self.next_line_label.hide()
        self._compact_text_layout.addWidget(self.next_line_label)
        self._compact_text_layout.addWidget(self.track_title_label)
        self._compact_text_layout.addWidget(self.status_label)
        self._lyric_transition = LyricTransitionLayer(self._compact_text_widget, (self.compact_label, self.next_line_label))
        self._sync_compact_text_spacing()
        self._compact_row = QHBoxLayout()
        self._compact_row.setContentsMargins(0, 0, 0, 0)
        self._compact_row.setSpacing(10)
        self._compact_row.addWidget(self.album_cover_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self._compact_row.addWidget(self._compact_text_widget, 1, Qt.AlignmentFlag.AlignVCenter)
        card_layout.addLayout(self._compact_row)
        card_layout.addWidget(self.settings_panel)

        self._lyric_glow = QGraphicsDropShadowEffect(self)
        self._lyric_glow.setBlurRadius(18)
        self._lyric_glow.setOffset(0, 0)
        self.compact_label.setGraphicsEffect(self._lyric_glow)

        self._apply_theme()
        self._refresh_compact_text()

    def _apply_theme(self) -> None:
        overlay_style_key = (self._overlay_text_color, self._lyric_text_color)
        if overlay_style_key != self._applied_overlay_style_key:
            self._applied_overlay_style_key = overlay_style_key
            next_lyric_color = QColor(self._overlay_text_color)
            if not next_lyric_color.isValid():
                next_lyric_color = QColor("#F4F4F4")
            next_lyric_color.setAlpha(153)
            self.ensurePolished()
            self.setStyleSheet(
                f"""
                QWidget#card {{
                    background: transparent;
                    border: none;
                }}
                QWidget#settingsPanel, QWidget#tabBody, QScrollArea, QTabWidget::pane {{
                    background: transparent;
                    border: none;
                }}
                QTabBar::tab {{
                    background: transparent;
                    color: {self._overlay_text_color};
                    border-bottom: 2px solid transparent;
                    padding: 8px 10px;
                    margin-bottom: 6px;
                }}
                QTabBar::tab:selected {{
                    background: rgba(255, 255, 255, 16);
                    border-bottom-color: {self._overlay_text_color};
                }}
                QPushButton:checked, QPushButton#primary {{
                    background: rgba(255, 255, 255, 38);
                    border-color: {self._overlay_text_color};
                }}
                QPushButton:hover {{ background: rgba(255, 255, 255, 32); }}
                QScrollBar:vertical {{ background: transparent; width: 8px; }}
                QScrollBar::handle:vertical {{ background: rgba(255, 255, 255, 65); min-height: 24px; border-radius: 4px; }}
                QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
                QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
                QLabel {{
                    color: {self._overlay_text_color};
                    background: transparent;
                }}
                QLabel#compactLyric {{
                    color: {self._lyric_text_color};
                }}
                QLabel#trackMeta {{
                    color: {self._lyric_text_color};
                }}
                QLabel#nextLyric {{
                    color: {next_lyric_color.name(QColor.NameFormat.HexArgb)};
                }}
                QLabel#taskbarPauseBadge {{
                    color: #E5E3E7;
                    background: #29262A;
                    border: 1px solid #59525A;
                    border-radius: 4px;
                    padding: 0 2px;
                }}
                QLabel#sectionTitle {{
                    color: {self._overlay_text_color};
                    font: 9pt "Segoe UI Semibold";
                    letter-spacing: 0.5px;
                    padding-bottom: 2px;
                }}
                QLabel#shortcutsGuide {{
                    color: {self._overlay_text_color};
                    background: rgba(255, 255, 255, 10);
                    border: 1px solid rgba(255, 255, 255, 18);
                    border-radius: 12px;
                    padding: 8px 10px;
                    font: 9pt "Segoe UI";
                }}
                QLineEdit {{
                    background: rgba(255, 255, 255, 20);
                    border: 1px solid rgba(255, 255, 255, 30);
                    border-radius: 10px;
                    color: {self._overlay_text_color};
                    padding: 6px 10px;
                    min-height: 32px;
                }}
                QComboBox, QFontComboBox, QSpinBox {{
                    background: rgba(255, 255, 255, 20);
                    border: 1px solid rgba(255, 255, 255, 30);
                    border-radius: 10px;
                    color: {self._overlay_text_color};
                    padding: 6px 10px;
                    min-height: 32px;
                }}
                QComboBox QAbstractItemView, QFontComboBox QAbstractItemView {{
                    background: #171717;
                    color: {self._overlay_text_color};
                    border: 1px solid rgba(255, 255, 255, 28);
                    selection-background-color: rgba(255, 255, 255, 20);
                    selection-color: {self._overlay_text_color};
                    outline: 0;
                }}
                QSpinBox::up-button, QSpinBox::down-button {{
                    background: rgba(255, 255, 255, 12);
                    border: none;
                    width: 18px;
                    margin: 2px;
                    border-radius: 6px;
                }}
                QSpinBox::up-arrow, QSpinBox::down-arrow {{
                    width: 0px;
                    height: 0px;
                }}
                QCheckBox {{
                    color: {self._overlay_text_color};
                    background: transparent;
                }}
                QPushButton, QToolButton {{
                    background: rgba(255, 255, 255, 20);
                    border: 1px solid rgba(255, 255, 255, 28);
                    border-radius: 10px;
                    color: {self._overlay_text_color};
                    padding: 6px 10px;
                }}
                QPushButton {{
                    min-height: 36px;
                }}
                QToolButton {{
                    min-width: 24px;
                    max-width: 24px;
                    min-height: 24px;
                    max-height: 24px;
                    padding: 0px;
                    font: 9pt "Segoe UI Semibold";
                }}
                """
            )
            self.compact_label.setObjectName("compactLyric")
            for label in (self.compact_label, self.track_title_label, self.next_line_label, self.status_label):
                label.style().unpolish(label)
                label.style().polish(label)

        if self._settings_theme != self._applied_settings_theme:
            self._applied_settings_theme = self._settings_theme
            self.settings_panel.ensurePolished()
            self.settings_panel.setStyleSheet(settings_stylesheet(self._settings_theme))

        if self._lyric_glow_color != self._applied_glow_color:
            self._applied_glow_color = self._lyric_glow_color
            self._lyric_glow.setColor(QColor(self._lyric_glow_color))

        self._apply_text_preferences()
        self.update()

    def _create_input(self, placeholder: str) -> QLineEdit:
        widget = QLineEdit()
        widget.setPlaceholderText(placeholder)
        return widget

    def _install_popup_topmost_guard(self, combo_box: QComboBox) -> None:
        popup_window = combo_box.view().window()
        popup_id = id(popup_window)
        if popup_id in self._guarded_popups:
            return
        self._guarded_popups.add(popup_id)
        popup_filter = _PopupTopmostFilter(self)
        popup_window.installEventFilter(popup_filter)
        self._popup_filters.append(popup_filter)

    def _create_field(self, label_text: str, input_widget: QWidget) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        label = QLabel(label_text)
        label.setFont(QFont("Segoe UI Semibold", 9))
        layout.addWidget(label)
        layout.addWidget(input_widget)
        return container

    def _create_section_title(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("sectionTitle")
        return label

    def _create_offset_field(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        label = QLabel("Lyric Offset (ms)")
        label.setFont(QFont("Segoe UI Semibold", 9))

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        minus_button = QPushButton("-100")
        minus_button.clicked.connect(lambda: self._adjust_offset(-100))

        reset_button = QPushButton("Reset")
        reset_button.clicked.connect(lambda: self.lyric_offset_input.setText("0"))

        plus_button = QPushButton("+100")
        plus_button.clicked.connect(lambda: self._adjust_offset(100))

        row.addWidget(self.lyric_offset_input, 1)
        row.addWidget(minus_button)
        row.addWidget(reset_button)
        row.addWidget(plus_button)

        layout.addWidget(label)
        layout.addLayout(row)
        return container

    def _adjust_offset(self, delta_ms: int) -> None:
        try:
            current_value = int(self.lyric_offset_input.text().strip() or "0")
        except ValueError:
            current_value = 0
        self.lyric_offset_input.setText(str(current_value + delta_ms))

    def load_config_values(self, config: AppConfig) -> None:
        self._loading_settings = True
        self._settings_theme = normalize_theme(config.settings_theme)
        self._taskbar_manual = config.taskbar_manual
        self._taskbar_width = config.taskbar_width
        self._taskbar_left = config.taskbar_left
        self._taskbar_bottom = config.taskbar_bottom
        self._saved_config = deepcopy(config)
        from .cinematic.preferences import normalize_options
        self._saved_config.cinematic_options = normalize_options(config.cinematic_options)
        self._playback_source = config.playback_source or WINDOWS_PLAYBACK_SOURCE
        self._lyric_toggle_color = config.lyric_toggle_color or "#1A1A1A"
        if not self._same_color(config.lyric_text_color, self._lyric_toggle_color):
            self._last_non_toggle_lyric_color = config.lyric_text_color or self._DEFAULT_LYRIC_COLOR
        elif not self._last_non_toggle_lyric_color or self._same_color(self._last_non_toggle_lyric_color, self._lyric_toggle_color):
            self._last_non_toggle_lyric_color = self._DEFAULT_LYRIC_COLOR
        if not self._settings_built:
            self._show_settings_button = config.show_settings_button
            self._show_hide_button = config.show_hide_button
            self._hover_buttons_enabled = config.hover_buttons_enabled
            self.apply_config_theme(config)
            self._sync_overlay_buttons_ui()
            self._apply_window_mode()
            self._loading_settings = False
            return
        self.client_id_input.setText(config.spotify_client_id)
        self.client_secret_input.setText(config.spotify_client_secret)
        self.redirect_uri_input.setText(config.spotify_redirect_uri)
        self.lyric_offset_input.setText(str(config.lyric_offset_ms or 0))
        self._lyric_font_family = config.lyric_font_family or "Segoe UI"
        self._lyric_font_size = max(8, config.lyric_font_size or 11)
        self._text_alignment = config.text_alignment or "left"
        self._display_style = config.display_style or CARD_DISPLAY_STYLE
        self._placement = config.placement
        self._placement_screen = config.placement_screen
        self._lyric_lines = config.lyric_lines or SINGLE_LYRIC_LINES
        self._track_info_mode = config.track_info_mode or TRACK_CHANGE_INFO_MODE
        self._track_info_gap_px = max(0, min(24, config.track_info_gap_px))
        self.font_family_input.setCurrentFont(QFont(self._lyric_font_family))
        self.font_size_input.setValue(self._lyric_font_size)
        self._set_alignment_selection(self._text_alignment)
        self._set_combo_data(self.display_style_input, self._display_style)
        self._set_combo_data(self.placement_input, self._placement)
        self._refresh_placement_screen_options(self._placement_screen)
        self.taskbar_manual_input.setChecked(config.taskbar_manual)
        self._set_combo_data(self.settings_theme_input, self._settings_theme)
        self.taskbar_width_input.setValue(config.taskbar_width)
        self.taskbar_left_input.setValue(config.taskbar_left)
        self.taskbar_bottom_input.setValue(config.taskbar_bottom)
        self._set_combo_data(self.lyric_lines_input, self._lyric_lines)
        self._set_combo_data(self.track_info_mode_input, self._track_info_mode)
        self._set_combo_data(self.display_preset_input, display_preset_for(config))
        self.overlay_color_input.setText(config.overlay_bg_color)
        self.text_color_input.setText(config.overlay_text_color)
        self.lyric_color_input.setText(config.lyric_text_color)
        self.glow_color_input.setText(config.lyric_glow_color)
        self.toggle_color_input.setText(config.lyric_toggle_color)
        self.auto_save_lrc_checkbox.setChecked(config.auto_save_fetched_lrc)
        self._show_album_cover = config.show_album_cover
        self._floating_cover_mode = config.floating_cover_mode or ALWAYS_FLOATING_COVER_MODE
        self._overlay_corner_radius = max(0, min(40, config.overlay_corner_radius))
        self.show_album_cover_checkbox.setChecked(config.show_album_cover)
        self._set_combo_data(self.floating_cover_mode_input, self._floating_cover_mode)
        self.track_info_gap_input.setValue(self._track_info_gap_px)
        self.overlay_corner_radius_input.setValue(self._overlay_corner_radius)
        self._show_settings_button = config.show_settings_button
        self._show_hide_button = config.show_hide_button
        self._hover_buttons_enabled = config.hover_buttons_enabled
        self.hover_buttons_checkbox.setChecked(config.hover_buttons_enabled)
        self.autostart_checkbox.setChecked(config.autostart_enabled)
        self._set_startup_visibility_selection(config.autostart_start_hidden)
        self.show_settings_checkbox.setChecked(config.show_settings_button)
        self.show_hide_checkbox.setChecked(config.show_hide_button)
        self.poll_interval_input.setValue(config.poll_interval_ms)
        self.lrclib_checkbox.setChecked(config.lrclib_enabled)
        self.presentation_buttons[config.cinematic_enabled].setChecked(True)
        self.cinematic_editor.load_options(config.cinematic_options)
        self.startup_visibility_input.setEnabled(config.autostart_enabled)
        self._sync_playback_source_ui()
        self._sync_overlay_buttons_ui()
        self._sync_album_cover_ui()
        self._refresh_compact_text()
        self.apply_config_theme(config)
        self._refresh_layout_after_settings_change()
        self._loading_settings = False
        self.settings_edited()

    def current_form_config(self) -> AppConfig:
        if not self._settings_built:
            return deepcopy(self._saved_config)
        try:
            lyric_offset_ms = int(self.lyric_offset_input.text().strip() or "0")
        except ValueError:
            lyric_offset_ms = 0

        return AppConfig(
            playback_source=self._playback_source,
            spotify_client_id=self.client_id_input.text().strip(),
            spotify_client_secret=self.client_secret_input.text().strip(),
            spotify_redirect_uri=self.redirect_uri_input.text().strip(),
            poll_interval_ms=self.poll_interval_input.value(),
            lrclib_enabled=self.lrclib_checkbox.isChecked(),
            auto_save_fetched_lrc=self.auto_save_lrc_checkbox.isChecked(),
            lyric_offset_ms=lyric_offset_ms,
            overlay_bg_color=self.overlay_color_input.text().strip() or "#0A0A0AEB",
            overlay_text_color=self.text_color_input.text().strip() or "#F4F4F4",
            lyric_text_color=self.lyric_color_input.text().strip() or "#F4F4F4",
            lyric_glow_color=self.glow_color_input.text().strip() or "#66CCFFFF",
            lyric_toggle_color=self.toggle_color_input.text().strip() or "#1A1A1A",
            lyric_font_family=self.font_family_input.currentFont().family().strip() or "Segoe UI",
            lyric_font_size=self.font_size_input.value(),
            text_alignment=self.text_alignment_input.currentData(),
            display_style=self.display_style_input.currentData(),
            placement=self.placement_input.currentData(),
            placement_screen=self.placement_screen_input.currentData(),
            settings_theme=self.settings_theme_input.currentData(),
            taskbar_manual=self.taskbar_manual_input.isChecked(),
            taskbar_width=self.taskbar_width_input.value(),
            taskbar_left=self.taskbar_left_input.value(),
            taskbar_bottom=self.taskbar_bottom_input.value(),
            lyric_lines=self.lyric_lines_input.currentData(),
            track_info_mode=self.track_info_mode_input.currentData(),
            show_album_cover=self.show_album_cover_checkbox.isChecked(),
            floating_cover_mode=self.floating_cover_mode_input.currentData(),
            track_info_gap_px=self.track_info_gap_input.value(),
            overlay_corner_radius=self.overlay_corner_radius_input.value(),
            show_settings_button=self.show_settings_checkbox.isChecked(),
            show_hide_button=self.show_hide_checkbox.isChecked(),
            hover_buttons_enabled=self.hover_buttons_checkbox.isChecked(),
            autostart_enabled=self.autostart_checkbox.isChecked(),
            autostart_start_hidden=bool(self.startup_visibility_input.currentData()),
            cinematic_enabled=self.presentation_buttons[True].isChecked(),
            cinematic_options=deepcopy(self.cinematic_editor.options),
        )

    @staticmethod
    def _theme_key_for(config: AppConfig) -> tuple:
        return (
            normalize_theme(config.settings_theme),
            config.taskbar_manual,
            config.taskbar_width,
            config.taskbar_left,
            config.taskbar_bottom,
            config.overlay_bg_color or "#0A0A0AEB",
            config.overlay_text_color or "#F4F4F4",
            config.lyric_text_color or "#F4F4F4",
            config.lyric_glow_color or "#66CCFFFF",
            config.lyric_toggle_color or "#1A1A1A",
            config.lyric_font_family or "Segoe UI",
            max(8, config.lyric_font_size or 11),
            config.text_alignment or "left",
            config.display_style or CARD_DISPLAY_STYLE,
            config.placement,
            config.placement_screen,
            config.lyric_lines or SINGLE_LYRIC_LINES,
            config.track_info_mode or TRACK_CHANGE_INFO_MODE,
            config.show_album_cover,
            config.floating_cover_mode or ALWAYS_FLOATING_COVER_MODE,
            max(0, min(24, config.track_info_gap_px)),
            max(0, min(40, config.overlay_corner_radius)),
        )

    def apply_config_theme(self, config: AppConfig) -> None:
        self._preview_theme_key = self._theme_key_for(config)
        self._settings_theme = normalize_theme(config.settings_theme)
        self._taskbar_manual = config.taskbar_manual
        self._taskbar_width = config.taskbar_width
        self._taskbar_left = config.taskbar_left
        self._taskbar_bottom = config.taskbar_bottom
        self._overlay_bg_color = config.overlay_bg_color or "#0A0A0AEB"
        self._overlay_text_color = config.overlay_text_color or "#F4F4F4"
        self._lyric_text_color = config.lyric_text_color or "#F4F4F4"
        self._lyric_glow_color = config.lyric_glow_color or "#66CCFFFF"
        self._lyric_toggle_color = config.lyric_toggle_color or "#1A1A1A"
        self._lyric_font_family = config.lyric_font_family or "Segoe UI"
        self._lyric_font_size = max(8, config.lyric_font_size or 11)
        self._text_alignment = config.text_alignment or "left"
        self._display_style = config.display_style or CARD_DISPLAY_STYLE
        self._placement = config.placement
        self._placement_screen = config.placement_screen
        self._lyric_lines = config.lyric_lines or SINGLE_LYRIC_LINES
        self._track_info_mode = config.track_info_mode or TRACK_CHANGE_INFO_MODE
        self._show_album_cover = config.show_album_cover
        self._floating_cover_mode = config.floating_cover_mode or ALWAYS_FLOATING_COVER_MODE
        self._track_info_gap_px = max(0, min(24, config.track_info_gap_px))
        self._overlay_corner_radius = max(0, min(40, config.overlay_corner_radius))
        self._sync_compact_text_spacing()
        self._apply_theme()
        self._sync_album_cover_ui()
        self._sync_placement_timer()

    def set_playback_source(self, playback_source: str) -> None:
        self._playback_source = playback_source or WINDOWS_PLAYBACK_SOURCE
        self._sync_playback_source_ui()
        self._refresh_layout_after_settings_change()

    def apply_display_preset(self, preset: str) -> None:
        values = display_preset_values(preset)
        if values is None:
            return
        self._display_style, self._lyric_lines, self._track_info_mode = values
        if self._settings_built:
            with (
                QSignalBlocker(self.display_style_input),
                QSignalBlocker(self.lyric_lines_input),
                QSignalBlocker(self.track_info_mode_input),
                QSignalBlocker(self.display_preset_input),
            ):
                self._set_combo_data(self.display_style_input, self._display_style)
                self._set_combo_data(self.lyric_lines_input, self._lyric_lines)
                self._set_combo_data(self.track_info_mode_input, self._track_info_mode)
                self._set_combo_data(self.display_preset_input, preset)
        else:
            self._saved_config = replace(self._saved_config, display_style=values[0],
                                         lyric_lines=values[1], track_info_mode=values[2])
        self._sync_overlay_buttons_ui()
        self._sync_album_cover_ui()
        self._refresh_compact_text()
        self._last_window_size = None
        self._apply_window_mode()
        self.update()

    def set_album_cover(self, data: bytes | None) -> bool:
        self._album_cover_source = None
        self._rounded_cover_cache = None
        self._cover_ui_state = None
        if data:
            buffer = QBuffer()
            buffer.setData(QByteArray(data))
            buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            reader = QImageReader(buffer)
            reader.setAutoTransform(True)
            size = reader.size()
            target = max(self._ALBUM_COVER_SIZE, round(self._ALBUM_COVER_SIZE * self.devicePixelRatioF()))
            if size.isValid() and max(size.width(), size.height()) > target:
                reader.setScaledSize(size.scaled(QSize(target, target), Qt.AspectRatioMode.KeepAspectRatio))
            image = reader.read()
            if not image.isNull():
                self._album_cover_source = QPixmap.fromImage(image)
            buffer.close()
        self._sync_album_cover_ui()
        return self._album_cover_source is not None

    def _sync_album_cover_ui(self) -> None:
        floating_visible = self._display_style == FLOATING_DISPLAY_STYLE and (
            self._floating_cover_mode == ALWAYS_FLOATING_COVER_MODE or self._mouse_over_overlay
        )
        should_show = (
            self._show_album_cover
            and not self._expanded
            and self._album_cover_source is not None
            and (self._placement == "taskbar_left" or self._placement == "free" or not self._lyrics_available)
            and (self._placement == "taskbar_left" or self._display_style == CARD_DISPLAY_STYLE or floating_visible)
        )
        cover_key = self._album_cover_source.cacheKey() if (should_show and self._album_cover_source is not None) else None
        alignment = (
            Qt.AlignmentFlag.AlignBottom
            if self._placement == "taskbar_left" and not self._expanded
            else Qt.AlignmentFlag.AlignVCenter
        )
        ui_state = (should_show, cover_key, alignment)
        if ui_state == self._cover_ui_state and (not self.album_cover_label.isHidden()) == should_show:
            return
        self._cover_ui_state = ui_state

        if should_show:
            self.album_cover_label.setPixmap(self._rounded_cover_pixmap(self._album_cover_source))
        else:
            self.album_cover_label.clear()
        self.album_cover_label.setVisible(should_show)
        self._sync_album_cover_alignment()
        self._last_window_size = None
        self._apply_window_mode_if_needed()
        self.update()

    def _rounded_cover_pixmap(self, source: QPixmap, size: int | None = None) -> QPixmap:
        target_size = self._ALBUM_COVER_SIZE if size is None else size
        cache_key = (source.cacheKey(), target_size)
        if self._rounded_cover_cache is not None and self._rounded_cover_cache[:2] == cache_key:
            return self._rounded_cover_cache[2]
        scaled = source.scaled(
            target_size,
            target_size,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = max(0, (scaled.width() - target_size) // 2)
        y = max(0, (scaled.height() - target_size) // 2)
        cropped = scaled.copy(x, y, target_size, target_size)
        rounded = QPixmap(target_size, target_size)
        rounded.fill(Qt.GlobalColor.transparent)
        painter = QPainter(rounded)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        radius = min(8.0, target_size / 2.0)
        path.addRoundedRect(QRectF(0, 0, target_size, target_size), radius, radius)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, cropped)
        painter.end()
        self._rounded_cover_cache = (source.cacheKey(), target_size, rounded)
        return rounded

    def _sync_album_cover_alignment(self) -> None:
        self._compact_row.setAlignment(
            self.album_cover_label,
            Qt.AlignmentFlag.AlignBottom if self._placement == "taskbar_left" and not self._expanded else Qt.AlignmentFlag.AlignVCenter,
        )
        self._compact_row.setAlignment(
            self._compact_text_widget,
            Qt.AlignmentFlag.AlignVCenter,
        )

    def _sync_compact_text_spacing(self) -> None:
        # Margins keep each gap independent so hidden rows leave no empty space.
        self.next_line_label.setContentsMargins(0, 6, 0, 0)
        self.track_title_label.setContentsMargins(0, self._track_info_gap_px, 0, 0)
        self.status_label.setContentsMargins(0, 6, 0, 0)

    def playback_source(self) -> str:
        return self._playback_source

    def set_overlay_buttons_visibility(
        self,
        show_settings_button: bool,
        show_hide_button: bool,
        hover_buttons_enabled: bool | None = None,
    ) -> None:
        self._show_settings_button = show_settings_button
        self._show_hide_button = show_hide_button
        if hover_buttons_enabled is not None:
            self._hover_buttons_enabled = hover_buttons_enabled
            if self._settings_built:
                self.hover_buttons_checkbox.setChecked(hover_buttons_enabled)
        self._sync_overlay_buttons_ui()
        self._refresh_layout_after_settings_change()

    def show_status(self, message: str) -> None:
        if message and self._expanded:
            self.settings_feedback.setText(message)
        new_status = message.strip()
        text_changed = new_status != self._status_text
        self._status_text = new_status
        if text_changed:
            self.status_label.setText(self._status_text)
        if self._placement == "taskbar_left" and not self._expanded:
            # Keep the general status row out of dock layout, even between polls.
            self.status_label.hide()
            return

        new_visible = bool(new_status) or self._expanded
        visibility_changed = new_visible != self.status_label.isVisible()
        if visibility_changed:
            self.status_label.setVisible(new_visible)
        self._refresh_compact_text()
        if (text_changed or visibility_changed) and not self._expanded:
            self._apply_window_mode()

    def toggle_settings(self) -> None:
        if self._expanded:
            self.close_settings_panel()
            return
        if self._compact_saved_position is None:
            self._compact_saved_position = (QPoint(self.pos()), self._user_positioned, QPoint(self._snap_pos) if self._snap_pos is not None else None)
        self._set_settings_expanded(True)

    def _set_settings_expanded(self, expanded: bool) -> None:
        if expanded:
            self.ensure_settings()
            self._refresh_placement_screen_options(self.placement_screen_input.currentData() or "")
        start = QRect(self.geometry())
        self._dock_animation.stop()
        self._resize_animation.stop()
        self._panel_animating = True
        self._expanded = expanded
        self._sync_placement_timer()
        self._pause_badge.hide()
        self._pause_badge_row.setContentsMargins(0, 0, 0, 0)
        self.setWindowOpacity(1.0)
        if expanded:
            self._card_widget.layout().setContentsMargins(16, 12, 16, 12)
            self.compact_label.setMinimumWidth(0)
            self.compact_label.setWordWrap(True)
            line_height = self.compact_label.fontMetrics().lineSpacing()
            self.compact_label.setMinimumHeight(max(32, line_height + 4))
            self.compact_label.setMaximumHeight(max(40, line_height * 2 + 6))
            self.album_cover_label.setFixedSize(self._ALBUM_COVER_SIZE, self._ALBUM_COVER_SIZE)
        self.settings_panel.show()
        self.status_label.setVisible(bool(self._status_text))
        self._compact_text_widget.show()
        self.settings_button.setText("×" if expanded else "...")
        self._sync_album_cover_ui()
        self._sync_playback_source_ui()
        self._sync_overlay_buttons_ui()
        width = self._target_window_width() + (0 if expanded else max(0, self._lyric_font_size - 11) * 16)
        lyric_width, text_width = self._compact_layout_widths(width)
        self._refresh_compact_text(compact_width=lyric_width, text_width=text_width)
        height = self._expanded_target_height(width) if expanded else self._compact_target_height(width)
        target = QRect(start.topLeft(), self.size())
        target.setSize(type(self.size())(width, height))
        if expanded:
            area = self._settings_available_geometry()
            target.moveLeft(min(max(target.x(), area.left()), area.right() - width + 1))
            target.moveTop(min(max(target.y(), area.top()), area.bottom() - height + 1))
        elif self._compact_saved_position is not None:
            pos, self._user_positioned, self._snap_pos = self._compact_saved_position
            target.moveTopLeft(pos)
        self._last_window_size = (width, height)
        self.setMinimumSize(0, self._COMPACT_MIN_HEIGHT)
        self._resize_animation.setDuration(220)
        self._resize_animation.setStartValue(start)
        self._resize_animation.setEndValue(target)
        self._resize_animation.start()

    def _panel_animation_frame(self, geometry) -> None:
        if not self._panel_animating:
            return
        # Reveal/collapse the form inside the changing window instead of letting
        # its minimum size force an instantaneous jump to the expanded geometry.
        header_height = self._compact_target_height(geometry.width())
        self.settings_panel.setMaximumHeight(max(0, geometry.height() - header_height - 6))

    def _finish_panel_animation(self) -> None:
        if not self._panel_animating:
            return
        self._panel_animating = False
        if self._expanded:
            self.settings_panel.setMaximumHeight(16777215)
            self.move(self._clamped_settings_horizontal_pos(self.pos()))
        else:
            self.settings_panel.hide()
            self.settings_panel.setMaximumHeight(0)
            self._compact_saved_position = None
            if self._placement != "free":
                self._apply_dock_geometry()
        self._sync_placement_timer()

    def close_settings_panel(self) -> None:
        if not self._expanded:
            return
        self.load_config_values(self._saved_config)
        self.cinematic_preview_requested.emit(deepcopy(self._saved_config.cinematic_options))
        self._set_settings_expanded(False)
        self.settings_closed.emit()

    def select_playback_source(self, source: str) -> None:
        self.set_playback_source(source)
        self.settings_edited()

    def preview_cinematic_options(self, options: dict) -> None:
        if self._loading_settings:
            return
        if self._expanded:
            self.cinematic_preview_requested.emit(options)
        self.settings_edited()

    def settings_edited(self, *args) -> None:
        if self._loading_settings or not hasattr(self, "cinematic_editor"):
            return
        current = self.current_form_config()
        dirty = current != self._saved_config
        self.apply_button.setEnabled(dirty)
        self.settings_feedback.setText("Unsaved changes" if dirty else "All changes saved")
        floating = current.display_style == FLOATING_DISPLAY_STYLE
        self.floating_cover_mode_input.setEnabled(floating and current.show_album_cover)
        if self._expanded:
            # Keep preview reversible; never persist through the preview path.
            theme_key = self._theme_key_for(current)
            if theme_key != self._preview_theme_key:
                colors = (current.overlay_bg_color, current.overlay_text_color, current.lyric_text_color,
                          current.lyric_glow_color, current.lyric_toggle_color)
                if all(QColor(color).isValid() for color in colors):
                    self.apply_config_theme(current)

    def sync_external_preferences(self, **updates) -> None:
        """Merge tray edits into both baseline and draft without replacing other fields."""
        baseline = replace(self._saved_config, **updates)
        draft = replace(self.current_form_config(), **updates)
        self.load_config_values(draft)
        from .cinematic.preferences import normalize_options
        baseline.cinematic_options = normalize_options(baseline.cinematic_options)
        self._saved_config = baseline
        self.settings_edited()

    def reset_settings_tab(self) -> None:
        fields = (
            ("settings_theme", "placement", "placement_screen", "taskbar_manual", "taskbar_width", "taskbar_left", "taskbar_bottom", "autostart_enabled", "autostart_start_hidden", "show_settings_button", "show_hide_button", "hover_buttons_enabled"),
            ("playback_source", "poll_interval_ms"),
            ("cinematic_enabled", "display_style", "lyric_lines", "track_info_mode", "lyric_font_family", "lyric_font_size", "text_alignment", "overlay_bg_color", "overlay_text_color", "lyric_text_color", "lyric_glow_color", "lyric_toggle_color", "show_album_cover", "floating_cover_mode", "track_info_gap_px", "overlay_corner_radius"),
            ("cinematic_options",),
            ("lyric_offset_ms", "lrclib_enabled", "auto_save_fetched_lrc"),
        )[self.settings_tabs.currentIndex()]
        defaults = default_config()
        baseline = self._saved_config
        draft = replace(self.current_form_config(), **{key: deepcopy(getattr(defaults, key)) for key in fields})
        self.load_config_values(draft)
        self._saved_config = baseline
        self.preview_cinematic_options(draft.cinematic_options)
        self.settings_edited()

    def apply_settings(self) -> bool:
        if self._settings_built:
            for spin in self.settings_panel.findChildren(QSpinBox):
                spin.interpretText()
        config = self.current_form_config()
        if config.playback_source == SPOTIFY_API_PLAYBACK_SOURCE:
            parsed = urlparse(config.spotify_redirect_uri)
            if not config.spotify_client_id or not config.spotify_client_secret or parsed.scheme not in ("http", "https") or not parsed.hostname:
                self.settings_tabs.setCurrentIndex(1)
                self.settings_feedback.setText("Complete Client ID, Client Secret and a valid redirect URL.")
                return False
        try:
            int(self.lyric_offset_input.text().strip() or "0")
        except ValueError:
            self.settings_tabs.setCurrentIndex(4)
            self.settings_feedback.setText("Lyric offset must be a whole number in milliseconds.")
            return False
        if not all(QColor(value).isValid() for value in (config.overlay_bg_color, config.overlay_text_color, config.lyric_text_color, config.lyric_glow_color, config.lyric_toggle_color)):
            self.settings_tabs.setCurrentIndex(2)
            self.settings_feedback.setText("Choose valid colors before saving.")
            return False
        self.save_requested.emit(config)
        return self._saved_config == config

    def save_and_close_settings(self) -> None:
        if self.apply_settings():
            self.close_settings_panel()

    def reset_to_default_settings(self) -> None:
        baseline = self._saved_config
        defaults = default_config()
        self.load_config_values(defaults)
        self._saved_config = baseline
        self.settings_edited()

    def confirm_reset_default_settings(self) -> None:
        confirmed = self._confirm_action(
            window_title="Reset Default",
            title_text="Reset settings to default?",
            message_text="This will replace the current form values with Lyricfy default settings. Save is still required to write them to .env.",
            confirm_text="Reset",
            danger=True,
        )
        if confirmed:
            self.reset_to_default_settings()

    def confirm_clear_downloaded_lyrics(self) -> None:
        confirmed = self._confirm_action(
            window_title="Clear Downloaded Lyrics",
            title_text="Clear downloaded lyrics?",
            message_text="This will delete all saved .lrc cache files. Downloaded lyrics can be fetched again later.",
            confirm_text="Delete",
            danger=True,
        )
        if confirmed:
            self.clear_lyrics_cache_requested.emit()

    def _confirm_action(
        self,
        *,
        window_title: str,
        title_text: str,
        message_text: str,
        confirm_text: str,
        danger: bool = False,
    ) -> bool:
        dialog = QDialog(self)
        dialog.setWindowTitle(window_title)
        dialog.setModal(True)
        dialog.setFixedWidth(360)
        dialog.setObjectName("confirmDialog")
        dialog.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        dialog.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        drag_offset = {"value": QPoint()}

        def start_drag(event) -> None:
            if event.button() == Qt.MouseButton.LeftButton:
                drag_offset["value"] = event.globalPosition().toPoint() - dialog.frameGeometry().topLeft()
                event.accept()

        def move_drag(event) -> None:
            if event.buttons() & Qt.MouseButton.LeftButton:
                dialog.move(event.globalPosition().toPoint() - drag_offset["value"])
                event.accept()

        def enable_drag(widget: QWidget) -> None:
            widget.mousePressEvent = start_drag
            widget.mouseMoveEvent = move_drag

        outer_layout = QVBoxLayout(dialog)
        outer_layout.setContentsMargins(12, 12, 12, 12)
        outer_layout.setSpacing(0)

        surface = QWidget()
        surface.setObjectName("confirmSurface")
        outer_layout.addWidget(surface)

        layout = QVBoxLayout(surface)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = QLabel(title_text)
        title.setObjectName("confirmTitle")

        message = QLabel(message_text)
        message.setObjectName("confirmMessage")
        message.setWordWrap(True)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 4, 0, 0)
        actions.setSpacing(8)

        cancel_button = QPushButton("Cancel")
        cancel_button.clicked.connect(dialog.reject)

        confirm_button = QPushButton(confirm_text)
        if danger:
            confirm_button.setObjectName("dangerButton")
        confirm_button.clicked.connect(dialog.accept)

        actions.addStretch(1)
        actions.addWidget(cancel_button)
        actions.addWidget(confirm_button)

        layout.addWidget(title)
        layout.addWidget(message)
        layout.addLayout(actions)

        for draggable_widget in (dialog, surface, title, message):
            enable_drag(draggable_widget)

        shadow = QGraphicsDropShadowEffect(dialog)
        shadow.setBlurRadius(30)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 180))
        surface.setGraphicsEffect(shadow)

        dialog.setStyleSheet(
            f"""
            QDialog#confirmDialog {{
                background: transparent;
            }}
            QWidget#confirmSurface {{
                background: rgba(3, 3, 4, 252);
                border: 2px solid rgba(255, 255, 255, 92);
                border-radius: 18px;
            }}
            QLabel {{
                color: {self._overlay_text_color};
                background: transparent;
            }}
            QLabel#confirmTitle {{
                font: 11pt "Segoe UI Semibold";
            }}
            QLabel#confirmMessage {{
                color: rgba(244, 244, 244, 204);
                font: 9pt "Segoe UI";
                line-height: 130%;
            }}
            QPushButton {{
                background: rgba(255, 255, 255, 18);
                border: 1px solid rgba(255, 255, 255, 42);
                border-radius: 10px;
                color: {self._overlay_text_color};
                min-height: 34px;
                min-width: 82px;
                padding: 6px 12px;
            }}
            QPushButton#dangerButton {{
                background: rgba(255, 76, 76, 64);
                border: 1px solid rgba(255, 130, 130, 112);
            }}
            QPushButton:hover {{
                background: rgba(255, 255, 255, 34);
            }}
            QPushButton#dangerButton:hover {{
                background: rgba(255, 76, 76, 86);
            }}
            """
        )
        return dialog.exec() == QDialog.DialogCode.Accepted

    def _emit_save(self) -> None:
        self.apply_settings()

    def trigger_reconnect_shortcut(self) -> None:
        if self._expanded and self.current_form_config() != self._saved_config:
            self.settings_feedback.setText("Apply changes before reconnecting.")
            return
        self.show_status("Spotify playback trying to reconnect...")
        QTimer.singleShot(0, self.reconnect_requested.emit)

    def toggle_lyric_color_shortcut(self) -> None:
        current_color = (self.lyric_color_input.text().strip() if self._settings_built else self._lyric_text_color).upper()
        toggle_color = (self.toggle_color_input.text().strip() if self._settings_built else self._lyric_toggle_color).upper()
        if self._same_color(current_color, toggle_color):
            next_color = self._last_non_toggle_lyric_color or self._DEFAULT_LYRIC_COLOR
        else:
            self._last_non_toggle_lyric_color = current_color
            next_color = toggle_color

        if self._settings_built:
            self.lyric_color_input.setText(next_color)
        updated_config = replace(self.current_form_config(), lyric_text_color=next_color)
        self.apply_config_theme(updated_config)
        if self._expanded:
            return
        self.show_status(f"Lyric color: {next_color}")
        self.lyric_color_toggle_requested.emit(updated_config)

    @staticmethod
    def _same_color(left: str, right: str) -> bool:
        left_text = (left or "").strip()
        right_text = (right or "").strip()
        left_color = QColor(left_text)
        right_color = QColor(right_text)
        if left_color.isValid() and right_color.isValid():
            return left_color == right_color
        return left_text.upper() == right_text.upper()

    def set_track(self, track: TrackInfo | None, lyrics_source: str = "") -> None:
        self.playback_status.setText("Connected — playing" if track and track.is_playing else "Connected — paused" if track else "Waiting for Spotify playback")
        paused = track is not None and not track.is_playing
        refresh_pause_badge = self._placement == "taskbar_left" and self._playback_paused != paused
        self._playback_paused = paused
        previous_compact_text = self.compact_label.text()
        previous_header_visible = self.track_title_label.isVisible()
        previous_header_text = self.track_title_label.text()
        normalized_source = (lyrics_source or "").strip().lower()
        self._lyrics_available = bool(normalized_source) and normalized_source not in {"none", "loading"}
        if track is None:
            self._lyric_transition.finish()
            self.compact_label.finish_transition()
            self.next_line_label.finish_transition()
            self._track_text = "Spotify is not playing"
            self._artist_text = "Waiting for playback"
            self._current_line_text = ""
            self._next_line_text = ""
            self._lyrics_available = False
            self._header_visible_until = 0.0
            self._no_lyrics_notice_until = 0.0
            self._refresh_compact_text()
            self._apply_window_mode_if_layout_changed(
                previous_compact_text,
                previous_header_text,
                previous_header_visible,
                force=refresh_pause_badge,
            )
            return

        previous_title = self._track_text
        previous_artist = self._artist_text
        self._track_text = track.title
        self._artist_text = track.artist
        if (
            self._track_text != previous_title
            or self._artist_text != previous_artist
            or not self._lyrics_available
        ):
            self._lyric_transition.finish()
            self.compact_label.finish_transition()
            self.next_line_label.finish_transition()
            self._current_line_text = ""
            self._next_line_text = ""
        if self._lyrics_available and (
            self._track_text != previous_title or self._artist_text != previous_artist
        ):
            self._header_visible_until = time.monotonic() + self._HEADER_VISIBLE_DURATION_SECONDS
        elif self._lyrics_available and self._header_visible_until <= 0.0:
            self._header_visible_until = time.monotonic() + self._HEADER_VISIBLE_DURATION_SECONDS
        elif not self._lyrics_available:
            self._header_visible_until = 0.0
        self._sync_album_cover_ui()
        self._refresh_compact_text()
        self._apply_window_mode_if_layout_changed(
            previous_compact_text,
            previous_header_text,
            previous_header_visible,
            force=refresh_pause_badge,
        )

    def set_lines(self, current_line: str, next_line: str, *, transition_ms: int | None = None) -> None:
        changed = (current_line.strip(), next_line.strip()) != (self._current_line_text, self._next_line_text)
        duration = (360 if changed else 0) if transition_ms is None else transition_ms
        animate = duration > 0 and self.isVisible() and bool(self._current_line_text)
        labels = (self.compact_label, self.next_line_label)
        previous = self._lyric_transition.snapshot() if animate else []
        if transition_ms == 0:
            self._lyric_transition.finish()
            for label in labels:
                label.finish_transition()
        previous_compact_text = self.compact_label.text()
        previous_header_visible = self.track_title_label.isVisible()
        previous_header_text = self.track_title_label.text()
        self._current_line_text = current_line.strip()
        self._next_line_text = next_line.strip()
        self._refresh_compact_text()
        if (
            (changed and self._placement != "free")
            or self.compact_label.text() != previous_compact_text
            or self.track_title_label.isVisible() != previous_header_visible
            or self.track_title_label.text() != previous_header_text
        ):
            self._apply_window_mode_if_needed()

        if animate:
            self.layout().activate()
            self._compact_text_layout.activate()
            self._lyric_transition.start(previous, duration, QColor(self._lyric_glow_color))

    def set_paused(self) -> None:
        self._lyric_transition.finish()
        self.compact_label.finish_transition()
        self.next_line_label.finish_transition()
        if self._placement == "taskbar_left" and not self._expanded:
            self.show_status("Playback paused")
            return
        self._status_text = "Playback paused"
        self.status_label.setText(self._status_text)
        self.status_label.setVisible(True)
        self._refresh_compact_text()
        self._apply_window_mode_if_needed()

    def show_no_lyrics_notice(self) -> None:
        self._no_lyrics_notice_until = time.monotonic() + self._NO_LYRICS_NOTICE_SECONDS
        self._refresh_compact_text()
        self._apply_window_mode_if_needed()

    def _refresh_compact_text(
        self,
        *,
        compact_width: int | None = None,
        text_width: int | None = None,
    ) -> None:
        title_text = self._track_text.strip()
        artist_text = self._artist_text.strip()
        if self._current_line_text:
            compact_text = self._current_line_text
        else:
            compact_text = f"{title_text} — {artist_text}" if title_text and artist_text else title_text or artist_text

        if self._lyrics_available:
            header_text = f"{title_text} - {artist_text}" if title_text and artist_text else title_text or artist_text
            if self._track_info_mode == ALWAYS_TRACK_INFO_MODE:
                show_small_track = bool(header_text)
            elif self._track_info_mode == NEVER_TRACK_INFO_MODE:
                show_small_track = False
            else:
                show_small_track = bool(header_text) and time.monotonic() < self._header_visible_until
        else:
            header_text = ""
            show_small_track = False

        docked = self._placement != "free" and not self._expanded
        if docked:
            show_small_track = False

        self.track_title_label.setText(
            self._elide_label_text(
                self.track_title_label,
                header_text,
                available_width=text_width or compact_width,
            )
        )
        self.track_title_label.setVisible(show_small_track)
        if docked and self._lyrics_available and self._current_line_text:
            text = " ".join(compact_text.split())
        elif docked or not self._lyrics_available:
            width = compact_width if compact_width is not None else max(1, self.compact_label.width())
            text = QFontMetrics(self.compact_label.font()).elidedText(" ".join(compact_text.split()), Qt.TextElideMode.ElideRight, max(1, width))
        else:
            text = self._format_compact_text(compact_text, available_width=compact_width)
        self.compact_label.setText(text)
        show_next = (
            not docked and self._lyrics_available
            and self._lyric_lines == CURRENT_NEXT_LYRIC_LINES
            and bool(self._current_line_text)
            and bool(self._next_line_text)
        )
        self.next_line_label.setText(
            self._format_next_line_text(
                self._next_line_text,
                available_width=text_width or compact_width,
            )
        )
        self.next_line_label.setVisible(show_next)
        self._sync_album_cover_alignment()
        self._schedule_transient_refresh()

    def _apply_text_preferences(self) -> None:
        text_pref_key = (self._lyric_font_family, self._lyric_font_size, self._text_alignment)
        if text_pref_key != self._applied_text_pref_key:
            self._applied_text_pref_key = text_pref_key
            compact_font = QFont(self._lyric_font_family, self._lyric_font_size)
            compact_font.setBold(True)
            self.compact_label.setFont(compact_font)
            line_height = self.compact_label.fontMetrics().lineSpacing()
            self.compact_label.setMaximumHeight(max(40, line_height * 2 + 6))
            self.compact_label.setMinimumHeight(max(32, line_height + 4))

            meta_font = QFont(self._lyric_font_family, max(8, self._lyric_font_size - 3))
            self.track_title_label.setFont(meta_font)
            self.status_label.setFont(meta_font)
            next_font = QFont(self._lyric_font_family, max(8, self._lyric_font_size - 2))
            next_font.setBold(False)
            self.next_line_label.setFont(next_font)

            alignment = self._qt_alignment(self._text_alignment)
            self.compact_label.setAlignment(alignment | Qt.AlignmentFlag.AlignVCenter)
            self.track_title_label.setAlignment(alignment | Qt.AlignmentFlag.AlignVCenter)
            self.status_label.setAlignment(alignment | Qt.AlignmentFlag.AlignVCenter)
            self.next_line_label.setAlignment(alignment | Qt.AlignmentFlag.AlignVCenter)
        self._refresh_compact_text()

    def _elide_label_text(
        self,
        label: QLabel,
        text: str,
        *,
        available_width: int | None = None,
    ) -> str:
        if not text:
            return ""
        target_width = available_width
        if target_width is None:
            target_width = label.width() or label.sizeHint().width() or label.minimumWidth()
        target_width = max(120, target_width)
        metrics = QFontMetrics(label.font())
        return metrics.elidedText(text, Qt.TextElideMode.ElideRight, target_width)

    def _format_compact_text(self, text: str, *, available_width: int | None = None) -> str:
        normalized = " ".join(text.split())
        if not normalized:
            return ""

        if available_width is None:
            available_width = self.compact_label.width() or self.compact_label.minimumWidth()
        available_width = max(180, available_width)
        metrics = QFontMetrics(self.compact_label.font())
        if metrics.horizontalAdvance(normalized) <= available_width:
            return normalized

        words = normalized.split(" ")
        first_line_words: list[str] = []
        second_line_words: list[str] = []

        for index, word in enumerate(words):
            candidate = " ".join(first_line_words + [word]).strip()
            if not first_line_words and metrics.horizontalAdvance(word) > available_width:
                first_line_words.append(metrics.elidedText(word, Qt.TextElideMode.ElideRight, available_width))
                second_line_words.extend(words[1:])
                break
            if not first_line_words or metrics.horizontalAdvance(candidate) <= available_width:
                first_line_words.append(word)
                continue
            second_line_words = words[index:]
            break

        first_line = " ".join(first_line_words).strip()
        if not second_line_words:
            return metrics.elidedText(first_line, Qt.TextElideMode.ElideRight, available_width)

        remaining = " ".join(second_line_words).strip()
        second_line = metrics.elidedText(remaining, Qt.TextElideMode.ElideRight, available_width)
        return f"{first_line}\n{second_line}"

    def _format_next_line_text(self, text: str, *, available_width: int | None = None) -> str:
        normalized = " ".join(text.split())
        if not normalized:
            return ""
        if available_width is None:
            available_width = self.next_line_label.width() or self.compact_label.minimumWidth()
        metrics = QFontMetrics(self.next_line_label.font())
        return metrics.elidedText(normalized, Qt.TextElideMode.ElideRight, max(180, available_width))

    def _set_alignment_selection(self, alignment: str) -> None:
        for index in range(self.text_alignment_input.count()):
            if self.text_alignment_input.itemData(index) == alignment:
                self.text_alignment_input.setCurrentIndex(index)
                return
        self.text_alignment_input.setCurrentIndex(0)

    @staticmethod
    def _set_combo_data(combo: QComboBox, value) -> None:
        for index in range(combo.count()):
            if combo.itemData(index) == value:
                combo.setCurrentIndex(index)
                return

    def _refresh_placement_screen_options(self, selected_screen: str) -> None:
        selected = (selected_screen or "").strip()
        screen_names = [screen.name() for screen in QApplication.screens()]
        with QSignalBlocker(self.placement_screen_input):
            self.placement_screen_input.clear()
            self.placement_screen_input.addItem("Current monitor", "")
            for name in screen_names:
                self.placement_screen_input.addItem(name, name)
            if selected and selected not in screen_names:
                self.placement_screen_input.addItem(f"{selected} (disconnected)", selected)
            self._set_combo_data(self.placement_screen_input, selected)

    def _apply_selected_display_preset(self) -> None:
        if self._loading_settings:
            return
        preset = self.display_preset_input.currentData()
        values = display_preset_values(preset)
        if values is None:
            return
        style, lyric_lines, track_info_mode = values
        with (
            QSignalBlocker(self.display_style_input),
            QSignalBlocker(self.lyric_lines_input),
            QSignalBlocker(self.track_info_mode_input),
        ):
            self._set_combo_data(self.display_style_input, style)
            self._set_combo_data(self.lyric_lines_input, lyric_lines)
            self._set_combo_data(self.track_info_mode_input, track_info_mode)
        self._display_style = style
        self._lyric_lines = lyric_lines
        self._track_info_mode = track_info_mode
        self._sync_overlay_buttons_ui()
        self._refresh_compact_text()
        self.update()
        self.settings_edited()

    def _sync_custom_display_preset(self) -> None:
        if self._loading_settings:
            return
        config = self.current_form_config()
        with QSignalBlocker(self.display_preset_input):
            self._set_combo_data(self.display_preset_input, display_preset_for(config))
        self._display_style = config.display_style
        self._lyric_lines = config.lyric_lines
        self._track_info_mode = config.track_info_mode
        self._sync_overlay_buttons_ui()
        self._refresh_compact_text()
        self.update()

    def _preview_card_hover_controls(self, enabled: bool) -> None:
        if self._loading_settings:
            return
        self._hover_buttons_enabled = enabled
        self._sync_overlay_buttons_ui()
        self._apply_window_mode_if_needed()
        self.update()

    def _preview_overlay_corner_radius(self, radius: int) -> None:
        if self._loading_settings:
            return
        self._overlay_corner_radius = max(0, min(40, radius))
        self.update()

    def _preview_track_info_gap(self, gap_px: int) -> None:
        if self._loading_settings:
            return
        self._track_info_gap_px = max(0, min(24, gap_px))
        self._sync_compact_text_spacing()
        self._last_window_size = None
        self._refresh_layout_after_settings_change()

    def _set_startup_visibility_selection(self, start_hidden: bool) -> None:
        for index in range(self.startup_visibility_input.count()):
            if bool(self.startup_visibility_input.itemData(index)) == start_hidden:
                self.startup_visibility_input.setCurrentIndex(index)
                return
        self.startup_visibility_input.setCurrentIndex(0)

    def _qt_alignment(self, alignment: str) -> Qt.AlignmentFlag:
        normalized = (alignment or "").strip().lower()
        if normalized == "center":
            return Qt.AlignmentFlag.AlignHCenter
        if normalized == "right":
            return Qt.AlignmentFlag.AlignRight
        return Qt.AlignmentFlag.AlignLeft

    def _sync_playback_source_ui(self) -> None:
        if not self._settings_built:
            return
        show_oauth_fields = self._playback_source == SPOTIFY_API_PLAYBACK_SOURCE
        self.credentials_section.setVisible(show_oauth_fields)
        self.playback_buttons[self._playback_source].setChecked(True)
        self.playback_note.setText("Spotify API uses your Developer app credentials. Apply to connect." if show_oauth_fields else "Reads Spotify from the Windows media session. No Developer credentials required.")

    def _sync_overlay_buttons_ui(self) -> None:
        if self._placement != "free" and not self._expanded:
            self.settings_button.hide()
            self.close_button.hide()
            return
        if self._uses_hover_controls():
            self.settings_button.setVisible(
                self._expanded or (self._mouse_over_overlay and self._show_settings_button)
            )
            self.close_button.setVisible(self._mouse_over_overlay and self._show_hide_button)
            return

        self.settings_button.setVisible(self._show_settings_button or self._expanded)
        self.close_button.setVisible(self._show_hide_button)

    def _uses_hover_controls(self) -> bool:
        return self._hover_buttons_enabled or (
            self._display_style == FLOATING_DISPLAY_STYLE and not self._expanded
        )

    def _refresh_layout_after_settings_change(self) -> None:
        if self._expanded:
            self._apply_window_mode()
            return
        self._apply_window_mode_if_needed()

    def _apply_window_mode_if_layout_changed(
        self,
        previous_compact_text: str,
        previous_header_text: str,
        previous_header_visible: bool,
        *,
        force: bool = False,
    ) -> None:
        if self._expanded:
            return
        if (
            force or self.compact_label.text() != previous_compact_text
            or self.track_title_label.text() != previous_header_text
            or self.track_title_label.isVisible() != previous_header_visible
        ):
            self._apply_window_mode()

    def _apply_window_mode_if_needed(self) -> None:
        if self._expanded:
            return
        self._apply_window_mode()

    def _compact_layout_widths(self, target_width: int) -> tuple[int, int]:
        outer_layout = self.layout()
        outer_margins = (
            outer_layout.contentsMargins()
            if outer_layout is not None
            else self.contentsMargins()
        )
        card_widget = self._card_widget
        card_layout = card_widget.layout() if card_widget is not None else None
        card_margins = card_layout.contentsMargins() if card_layout is not None else outer_margins
        content_width = max(320, target_width - outer_margins.left() - outer_margins.right())
        card_width = max(280, content_width - card_margins.left() - card_margins.right())
        cover_width = self._ALBUM_COVER_SIZE + self._compact_row.spacing()
        if self.album_cover_label.isHidden():
            cover_width = 0
        text_width = max(180, card_width - cover_width)
        visible_buttons = [
            button for button in (self.settings_button, self.close_button) if not button.isHidden()
        ]
        buttons_width = sum(button.sizeHint().width() for button in visible_buttons)
        header_spacing = self._header_layout.spacing() * len(visible_buttons)
        lyric_width = max(180, text_width - buttons_width - header_spacing)
        return lyric_width, text_width

    def _compact_text_width_for_window(self, target_width: int) -> int:
        lyric_width, _ = self._compact_layout_widths(target_width)
        return lyric_width

    def _schedule_transient_refresh(self) -> None:
        deadlines = []
        now = time.monotonic()
        if self._header_visible_until > now:
            deadlines.append(self._header_visible_until)
        if self._no_lyrics_notice_until > now:
            deadlines.append(self._no_lyrics_notice_until)

        if not deadlines:
            self._transient_refresh_timer.stop()
            return

        delay_ms = max(50, int((min(deadlines) - now) * 1000) + 10)
        self._transient_refresh_timer.start(delay_ms)

    def _refresh_timed_overlay_state(self) -> None:
        previous_compact_text = self.compact_label.text()
        previous_header_text = self.track_title_label.text()
        previous_header_visible = self.track_title_label.isVisible()
        self._refresh_compact_text()
        if self._expanded:
            return
        if (
            self.track_title_label.text() != previous_header_text
            or self.track_title_label.isVisible() != previous_header_visible
            or self.compact_label.text() != previous_compact_text
        ):
            self._apply_window_mode()

    def _apply_window_mode(self) -> None:
        if self._panel_animating:
            return
        if self._dragging:
            self._layout_refresh_pending = True
            return
        if self._placement != "free" and not self._expanded:
            self._apply_dock_geometry()
            return
        self._pause_badge.hide()
        self._pause_badge_row.setContentsMargins(0, 0, 0, 0)
        self.setWindowOpacity(1.0)
        self._dock_animation.stop()
        self.compact_label.setMinimumWidth(500)
        self._card_widget.layout().setContentsMargins(16, 12, 16, 12)
        self.compact_label.setWordWrap(True)
        self.compact_label.setMinimumHeight(max(32, self.compact_label.fontMetrics().lineSpacing() + 4))
        self.compact_label.setMaximumHeight(max(40, self.compact_label.fontMetrics().lineSpacing() * 2 + 6))
        self.album_cover_label.setFixedSize(self._ALBUM_COVER_SIZE, self._ALBUM_COVER_SIZE)
        self._sync_placement_timer()
        width_bonus = 0 if self._expanded else max(0, self._lyric_font_size - 11) * 16
        target_width = self._target_window_width() + width_bonus
        if self._expanded:
            target_height = self._expanded_target_height(target_width)
        else:
            lyric_width, text_width = self._compact_layout_widths(target_width)
            # Artwork plus both buttons leave less than 500 px; a larger minimum covers them.
            self.compact_label.setMinimumWidth(min(500, lyric_width))
            self._refresh_compact_text(compact_width=lyric_width, text_width=text_width)
            target_height = self._compact_target_height(target_width)
        target_size = (target_width, target_height)
        self.setMinimumSize(0 if self._expanded else target_width, self._COMPACT_MIN_HEIGHT)
        if self._last_window_size == target_size:
            return
        self._last_window_size = target_size
        if self._expanded and self.isVisible():
            self._resize_animation.stop()
            self.resize(target_width, target_height)
            self.move(self._clamped_settings_horizontal_pos(self.pos()))
            return
        self._resize_animation.stop()
        self.resize(target_width, target_height)
        self._reposition_after_resize()

    def _sync_placement_timer(self) -> None:
        should_run = (
            self._placement != "free"
            and not self._expanded
            and not self._panel_animating
            and not self._hide_requested
            and self.isVisible()
        )
        if should_run:
            if not self._placement_timer.isActive():
                self._placement_timer.start()
        elif self._placement_timer.isActive():
            self._placement_timer.stop()

    def _refresh_placement(self) -> None:
        if self._placement != "free" and not self._expanded and not self._panel_animating and not self._hide_requested:
            self._apply_dock_geometry()

    def _apply_dock_geometry(self) -> None:
        self._resize_animation.stop()
        self._sync_placement_timer()
        screens = QApplication.screens()
        screen = next((item for item in screens if item.name() == self._placement_screen), None)
        screen = screen or self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        area = None
        if self._placement == "taskbar_left":
            from .platform.taskbar_windows import taskbar_left_area
            key = (screen.name(), screen.geometry().getRect(), screen.devicePixelRatio())
            if not self._taskbar_manual:
                now = time.monotonic()
                detection_interval = (
                    5.0 if (self._taskbar_area is not None and self._taskbar_area == self._taskbar_candidate) else 0.9
                )
                if key != self._taskbar_detection_key or now - self._taskbar_detection_time >= detection_interval:
                    if key != self._taskbar_detection_key:
                        from .platform.taskbar_accessibility import invalidate_controls

                        invalidate_controls()
                    detected = taskbar_left_area(screen)
                    if key != self._taskbar_detection_key:
                        self._taskbar_area = detected
                    elif detected is not None and detected == self._taskbar_candidate:
                        self._taskbar_area = detected
                    self._taskbar_candidate = detected
                    self._taskbar_detection_key = key
                    self._taskbar_detection_time = now
                area = self._taskbar_area
                if area is not None:
                    area = area.adjusted(5, 0, 0, 0).translated(0, -5)
                if area is not None and self.settings_feedback.text().startswith("Start detection unavailable"):
                    self.settings_feedback.clear()
            if area is None:
                geometry = screen.geometry()
                left = min(self._taskbar_left, max(0, geometry.width() - 96))
                bottom = geometry.bottom() - min(self._taskbar_bottom, max(0, geometry.height() - 48))
                area = QRect(geometry.x() + left, bottom - 47,
                             min(self._taskbar_width if self._taskbar_manual else max(620, self._taskbar_width), geometry.width() - left), 48)
                if not self._taskbar_manual:
                    self.settings_feedback.setText("Start detection unavailable; using manual taskbar bounds. Adjust width and insets to avoid Windows controls.")
        self.setWindowOpacity(1.0)
        self._sync_album_cover_alignment()
        card = self._card_widget
        taskbar = self._placement == "taskbar_left"
        left_padding, top_padding, right_padding, bottom_padding = (0, 6, 16, 0) if taskbar else (16, 6, 16, 6)
        if card is not None:
            card.layout().setContentsMargins(left_padding, top_padding, right_padding, bottom_padding)
        self.status_label.hide()
        self._sync_overlay_buttons_ui()
        content = self._current_line_text or " — ".join(filter(None, (self._track_text, self._artist_text)))
        base_height = min(48, area.height()) if area is not None else 48
        cover_size = self._ALBUM_COVER_SIZE if taskbar else max(16, base_height - 16)
        self.album_cover_label.setFixedSize(cover_size, cover_size)
        if self._album_cover_source is not None and not self.album_cover_label.isHidden():
            pixmap = self._rounded_cover_pixmap(self._album_cover_source, size=cover_size)
            if self.album_cover_label.pixmap().cacheKey() != pixmap.cacheKey():
                self.album_cover_label.setPixmap(pixmap)
        cover_width = cover_size + 10 if not self.album_cover_label.isHidden() else 0
        width = area.width() if area is not None else min(480, max(1, screen.availableGeometry().width() - 16))
        wrap = bool(self._lyrics_available and self._current_line_text)
        self.compact_label.setWordWrap(wrap)
        # A positive explicit minimum overrides Qt's longest-word minimum in narrow taskbars.
        self.compact_label.setMinimumWidth(1 if taskbar else 0)
        self.compact_label.setMinimumHeight(0)
        text_width = max(1, width - left_padding - right_padding - cover_width)
        metrics = QFontMetrics(self.compact_label.font())
        text_height = metrics.boundingRect(QRect(0, 0, text_width, 100000), Qt.TextFlag.TextWordWrap, " ".join(content.split())).height() if wrap else metrics.lineSpacing()
        vertical_padding = top_padding + bottom_padding
        show_pause = taskbar and self._playback_paused
        pause_height = 0
        if show_pause:
            self._pause_badge.ensurePolished()
            margins = self._pause_badge.contentsMargins()
            full_width = self._pause_badge.fontMetrics().horizontalAdvance(self._PAUSE_BADGE_TEXT) + margins.left() + margins.right()
            self._pause_badge.setText(self._PAUSE_BADGE_TEXT if full_width <= text_width else "⏸")
            self._pause_badge.setMaximumWidth(min(text_width, self._pause_badge.sizeHint().width()))
            pause_height = self._pause_badge.sizeHint().height() + self._PAUSE_BADGE_GAP
        self._pause_badge_row.setContentsMargins(0, 0, 0, self._PAUSE_BADGE_GAP if show_pause else 0)
        self._pause_badge.setVisible(show_pause)
        content_height = max(base_height, text_height + vertical_padding, cover_size + vertical_padding if cover_width else 0)
        # Grow by the badge height so the underlying text stays anchored in the same place.
        height = min(screen.geometry().height(), content_height + pause_height)
        self.compact_label.setMaximumHeight(max(1, height - vertical_padding - pause_height))
        self._refresh_compact_text(compact_width=text_width)
        self.setMinimumSize(0, 0)
        target = (QRect(area.x(), max(screen.geometry().top(), area.bottom() - height + 1), width, height)
                  if area is not None else dock_geometry(self._placement, screen.geometry(), screen.availableGeometry(), width, height))
        self._last_window_size = (width, height)
        if self._dock_animation.state() == QPropertyAnimation.State.Running and self._dock_animation.endValue() == target:
            return
        self._dock_animation.stop()
        if self.isVisible() and not self._dock_initializing and self.geometry() != target:
            self._dock_animation.setStartValue(self.geometry())
            self._dock_animation.setEndValue(target)
            self._dock_animation.start()
        else:
            self.setGeometry(target)

    def _target_window_width(self) -> int:
        if not self._expanded:
            return self._COMPACT_WINDOW_WIDTH
        available = self._settings_available_geometry()
        return min(860, max(1, available.width() - 32))

    def _settings_available_geometry(self) -> QRect:
        screen = self.screen() or QApplication.primaryScreen()
        return screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)

    def _expanded_target_height(self, target_width: int) -> int:
        return min(720, max(1, self._settings_available_geometry().height() - 32))

    def _animate_window_resize(self, target_width: int, target_height: int) -> None:
        current_geometry = self.geometry()
        target_geometry = QRect(current_geometry)
        target_geometry.setWidth(target_width)
        target_geometry.setHeight(target_height)

        if not self._user_positioned or self._snap_pos is None:
            screen = self.screen() or QApplication.primaryScreen()
            if screen is not None:
                available = screen.availableGeometry()
                target_geometry.moveLeft(available.x() + (available.width() - target_width) // 2)
                target_geometry.moveTop(available.y() + 12)

        if current_geometry == target_geometry:
            return

        self._resize_animation.stop()
        self._resize_animation.setStartValue(current_geometry)
        self._resize_animation.setEndValue(target_geometry)
        self._resize_animation.start()

    def _compact_target_height(self, target_width: int) -> int:
        # Recalculate compact height only from visible compact-mode widgets.
        self.layout().activate()

        outer_layout = self.layout()
        outer_margins = outer_layout.contentsMargins()
        outer_height = outer_margins.top() + outer_margins.bottom()

        card_widget = self._card_widget
        card_layout = card_widget.layout() if card_widget is not None else None
        card_margins = card_layout.contentsMargins() if card_layout is not None else outer_margins
        _, text_width = self._compact_layout_widths(target_width)
        self._compact_text_layout.invalidate()
        text_height = self._compact_text_layout.heightForWidth(text_width)
        if text_height <= 0:
            text_height = self._compact_text_layout.sizeHint().height()

        row_height = max(
            text_height,
            self._ALBUM_COVER_SIZE if not self.album_cover_label.isHidden() else 0,
        )
        total = outer_height + card_margins.top() + card_margins.bottom() + row_height
        return max(self._COMPACT_MIN_HEIGHT, total)

    def _position_top_center(self) -> None:
        home_pos = self._home_position()
        if home_pos is None:
            return
        self.move(home_pos)
        if self._snap_pos is None:
            self._snap_pos = self.pos()

    def _home_position(self) -> QPoint | None:
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return None
        geometry = screen.availableGeometry()
        return QPoint(
            geometry.x() + (geometry.width() - self.width()) // 2,
            geometry.y() + 12,
        )

    def snap_to_home(self) -> None:
        home_pos = self._home_position()
        if home_pos is None:
            return
        self._resize_animation.stop()
        self._drag_press_global = None
        self._drag_start_window_pos = None
        self._dragging = False
        self._layout_refresh_pending = False
        self._user_positioned = False
        self._snap_pos = home_pos
        self.move(home_pos)

    def _reposition_after_resize(self) -> None:
        if self._dragging:
            self._layout_refresh_pending = True
            return
        if self._user_positioned and self._snap_pos is not None:
            if self._expanded:
                self._snap_pos = self._clamped_settings_horizontal_pos(self._snap_pos)
            else:
                self._snap_pos = self._clamped_compact_horizontal_pos(self._snap_pos)
            self.move(self._snap_pos)
            return
        self._position_top_center()

    def _horizontal_screen_geometry(self, pos: QPoint) -> QRect | None:
        screen = QApplication.screenAt(pos) or self.screen() or QApplication.primaryScreen()
        if screen is None:
            return None
        return screen.availableGeometry()

    def _clamped_settings_horizontal_pos(self, pos: QPoint) -> QPoint:
        available = self._horizontal_screen_geometry(pos)
        if available is None:
            return pos
        max_x = available.right() - self.width() + 1
        clamped_x = min(max(pos.x(), available.left()), max(available.left(), max_x))
        max_y = available.bottom() - self.height() + 1
        clamped_y = min(max(pos.y(), available.top()), max(available.top(), max_y))
        return QPoint(clamped_x, clamped_y)

    def _clamped_compact_horizontal_pos(self, pos: QPoint) -> QPoint:
        available = self._horizontal_screen_geometry(pos)
        if available is None:
            return pos
        visible_width = min(self._MIN_VISIBLE_DRAG_WIDTH, self.width())
        min_x = available.left() - self.width() + visible_width
        max_x = available.right() - visible_width + 1
        clamped_x = min(max(pos.x(), min_x), max_x)
        if clamped_x == pos.x():
            return pos
        return QPoint(clamped_x, pos.y())

    def _on_screen_changed(self, screen) -> None:
        self._last_screen = screen
        self._last_window_size = None
        self._resize_animation.stop()
        self._finish_panel_animation()
        if self._dragging:
            self._layout_refresh_pending = True
            return
        self._apply_window_mode()

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)
        screen = self.screen()
        if screen is not self._last_screen:
            self._on_screen_changed(screen)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        window_handle = self.windowHandle()
        if window_handle is not None and not self._screen_signal_connected:
            window_handle.screenChanged.connect(self._on_screen_changed)
            self._screen_signal_connected = True
        self._last_screen = self.screen()
        suppress_windows_native_frame(self)
        force_windows_topmost(self)
        QTimer.singleShot(0, lambda: suppress_windows_native_frame(self))
        QTimer.singleShot(0, lambda: force_windows_topmost(self))
        if not self._hide_requested:
            self._topmost_timer.start()
        self._sync_placement_timer()
        if not self._initial_positioned:
            self._apply_window_mode()
            self._initial_positioned = True
        QTimer.singleShot(0, self._finalize_initial_placement)

    def _finalize_initial_placement(self) -> None:
        if not self.isVisible() or self._hide_requested or self._expanded or self._panel_animating:
            return
        if self._placement != "free":
            # Native frame removal and the first layout pass can adjust the
            # geometry after showEvent. Reapply the same anchor once they settle.
            self._dock_initializing = True
            self.layout().activate()
            self._compact_text_layout.activate()
            self._apply_dock_geometry()
            self.layout().activate()
        self._dock_initializing = False

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._refresh_compact_text()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            QTimer.singleShot(0, self._restore_visible_above_shell)
        elif event.type() == QEvent.Type.WindowDeactivate:
            QTimer.singleShot(0, self._keep_topmost_above_shell)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._lyric_transition.finish()
        self.compact_label.finish_transition()
        self.next_line_label.finish_transition()
        super().hideEvent(event)
        self._sync_placement_timer()
        if self._allow_exit or self._hide_requested:
            return
        if event.spontaneous():
            QTimer.singleShot(0, self._restore_visible_above_shell)

    def _keep_topmost_above_shell(self) -> None:
        if (
            self._allow_exit
            or self._hide_requested
            or not self.isVisible()
            or self.isMinimized()
            or QApplication.activePopupWidget() is not None
            or QApplication.activeModalWidget() is not None
        ):
            return
        force_windows_topmost(self, only_if_needed=True)

    def _restore_visible_above_shell(self) -> None:
        if self._allow_exit or self._hide_requested:
            return
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        force_windows_topmost(self)

    def enterEvent(self, event) -> None:  # noqa: N802
        super().enterEvent(event)
        if self._dragging:
            return
        self._mouse_over_overlay = True
        if self._uses_hover_controls():
            self._sync_overlay_buttons_ui()
            self._apply_window_mode_if_needed()
        if self._display_style == FLOATING_DISPLAY_STYLE:
            self._sync_album_cover_ui()
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        super().leaveEvent(event)
        if self._dragging:
            return
        self._mouse_over_overlay = False
        if self._uses_hover_controls():
            self._sync_overlay_buttons_ui()
            self._apply_window_mode_if_needed()
        if self._display_style == FLOATING_DISPLAY_STYLE:
            self._sync_album_cover_ui()
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        if (
            self._display_style == FLOATING_DISPLAY_STYLE
            and not self._expanded
            and not self._mouse_over_overlay
        ):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(255, 255, 255, 18), 1))
        background = self._overlay_background_qcolor()
        if self._expanded or self._panel_animating:
            background = QColor(PALETTES[self._settings_theme][0])
        if self._display_style == FLOATING_DISPLAY_STYLE and not self._expanded:
            background.setAlpha(min(background.alpha(), 72))
        painter.setBrush(background)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = min(
            float(self._overlay_corner_radius),
            max(0.0, rect.height() / 2),
            max(0.0, rect.width() / 2),
        )
        painter.drawRoundedRect(rect, radius, radius)

    def _overlay_background_qcolor(self) -> QColor:
        color = QColor(self._overlay_bg_color)
        if color.isValid():
            return color
        return QColor(10, 10, 10, 235)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._prepare_drag(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_press_global is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._continue_drag(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._drag_press_global is not None:
            self._finish_drag()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _prepare_drag(self, global_pos: QPoint) -> None:
        if self._placement != "free" and not self._expanded:
            return
        self._drag_press_global = QPoint(global_pos)
        self._drag_start_window_pos = self.pos()
        self._dragging = False

    def _continue_drag(self, global_pos: QPoint) -> bool:
        if self._drag_press_global is None or self._drag_start_window_pos is None:
            return False

        delta = global_pos - self._drag_press_global
        if not self._dragging:
            distance = max(abs(delta.x()), abs(delta.y()))
            if distance < self._DRAG_START_DISTANCE:
                return False
            self._dragging = True
            self._mouse_over_overlay = True
            self._resize_animation.stop()
            self._topmost_timer.stop()

        self.move(self._drag_start_window_pos + delta)
        return True

    def _finish_drag(self) -> bool:
        was_dragging = self._dragging
        if was_dragging:
            self._snap_pos = self.pos()
            self._user_positioned = True

        self._drag_press_global = None
        self._drag_start_window_pos = None
        self._dragging = False

        if was_dragging and not self._allow_exit and not self._hide_requested and self.isVisible():
            self._topmost_timer.start()
            force_windows_topmost(self)

        if was_dragging or self._layout_refresh_pending:
            self._layout_refresh_pending = False
            self._last_window_size = None
            self._sync_overlay_buttons_ui()
            self._sync_album_cover_ui()
            self._apply_window_mode()
            self.update()

        return was_dragging

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_H and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.snap_to_home()
            event.accept()
            return
        if event.key() == Qt.Key.Key_R and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.trigger_reconnect_shortcut()
            event.accept()
            return
        if event.key() == Qt.Key.Key_C and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.toggle_lyric_color_shortcut()
            event.accept()
            return
        if event.key() == Qt.Key.Key_S and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.toggle_settings()
            event.accept()
            return
        if event.key() == Qt.Key.Key_F and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.hide_to_tray()
            event.accept()
            return
        super().keyPressEvent(event)

    def request_close(self) -> None:
        self.hide_to_tray()
        self.hide_requested.emit()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._allow_exit:
            super().closeEvent(event)
            return
        event.ignore()
        self.request_close()

    def show_from_tray(self) -> None:
        self._hide_requested = False
        was_visible = self.isVisible()
        self.show()
        self.raise_()
        self.activateWindow()
        self._topmost_timer.start()
        self._sync_placement_timer()
        force_windows_topmost(self)
        if not was_visible:
            self.overlay_shown.emit()

    def hide_to_tray(self) -> None:
        if self._expanded:
            self.close_settings_panel()
        if self._panel_animating:
            self._resize_animation.setCurrentTime(self._resize_animation.duration())
        was_visible = self.isVisible()
        self._hide_requested = True
        self._topmost_timer.stop()
        self._placement_timer.stop()
        self.hide()
        if was_visible:
            self.overlay_hidden.emit()

    def open_settings_from_tray(self) -> None:
        self._hide_requested = False
        was_visible = self.isVisible()
        if not was_visible:
            self.show()
        self._topmost_timer.start()
        if not self._expanded:
            self.toggle_settings()
        self.raise_()
        self.activateWindow()
        force_windows_topmost(self)
        if not was_visible:
            self.overlay_shown.emit()

    def allow_exit(self) -> None:
        self._allow_exit = True


def create_application() -> QApplication:
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app
