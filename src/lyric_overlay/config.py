from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from .cinematic.preferences import DEFAULTS, decode_options, encode_options
from .settings_theme import normalize_theme


def _repo_base_dir() -> Path:
    # Root proyek saat dijalankan dari source code.
    return Path(__file__).resolve().parents[2]


def _runtime_base_dir() -> Path:
    # Saat build .exe, file runtime mengikuti lokasi executable.
    # Saat mode development, gunakan root repository.
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return _repo_base_dir()


def _resource_dir() -> Path:
    # PyInstaller mengekstrak resource sementara ke _MEIPASS.
    # Jika tidak ada, resource diambil langsung dari repository.
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return _repo_base_dir()


def _user_data_dir() -> Path:
    # Data user disimpan di APPDATA pada Windows, dengan fallback ke home.
    appdata = os.getenv("APPDATA")
    if appdata:
        return Path(appdata) / "Lyricfy"
    return Path.home() / ".lyricfy"


REPO_BASE_DIR = _repo_base_dir()
BASE_DIR = _runtime_base_dir()
RESOURCE_DIR = _resource_dir()
# Pada build .exe, data writable dipisah ke folder user.
# Saat development, data tetap berada di folder proyek.
APP_DATA_DIR = _user_data_dir() if getattr(sys, "frozen", False) else BASE_DIR
ASSETS_DIR = APP_DATA_DIR / "assets"
LRC_DIR = ASSETS_DIR / "lrc"
FETCHED_LRC_DIR = LRC_DIR / "downloaded"
TOKEN_CACHE = APP_DATA_DIR / ".spotify_cache"
# The downloader needs other scopes; sharing one cache forces repeated logins.
DOWNLOADER_TOKEN_CACHE = APP_DATA_DIR / ".downloader.spotify_cache"
ENV_FILE = APP_DATA_DIR / ".env"
FALLBACK_ENV_FILE = BASE_DIR / ".env"
ICON_FILE = RESOURCE_DIR / "icon.ico"
WINDOWS_PLAYBACK_SOURCE = "windows"
SPOTIFY_API_PLAYBACK_SOURCE = "spotify_api"
PLAYBACK_SOURCES = {WINDOWS_PLAYBACK_SOURCE, SPOTIFY_API_PLAYBACK_SOURCE}
TEXT_ALIGNMENTS = {"left", "center", "right"}
CARD_DISPLAY_STYLE = "card"
FLOATING_DISPLAY_STYLE = "floating"
DISPLAY_STYLES = {CARD_DISPLAY_STYLE, FLOATING_DISPLAY_STYLE}
SINGLE_LYRIC_LINES = "single"
CURRENT_NEXT_LYRIC_LINES = "current_next"
LYRIC_LINES_MODES = {SINGLE_LYRIC_LINES, CURRENT_NEXT_LYRIC_LINES}
TRACK_CHANGE_INFO_MODE = "track_change"
ALWAYS_TRACK_INFO_MODE = "always"
NEVER_TRACK_INFO_MODE = "never"
TRACK_INFO_MODES = {TRACK_CHANGE_INFO_MODE, ALWAYS_TRACK_INFO_MODE, NEVER_TRACK_INFO_MODE}
ALWAYS_FLOATING_COVER_MODE = "always"
HOVER_FLOATING_COVER_MODE = "hover"
FLOATING_COVER_MODES = {ALWAYS_FLOATING_COVER_MODE, HOVER_FLOATING_COVER_MODE}
CARD_DEFAULT_PRESET = "card_default"
FLOATING_MINIMAL_PRESET = "floating_minimal"
FLOATING_CONTEXT_PRESET = "floating_context"
CUSTOM_DISPLAY_PRESET = "custom"
DISPLAY_PRESETS = {
    CARD_DEFAULT_PRESET: (CARD_DISPLAY_STYLE, SINGLE_LYRIC_LINES, TRACK_CHANGE_INFO_MODE),
    FLOATING_MINIMAL_PRESET: (FLOATING_DISPLAY_STYLE, SINGLE_LYRIC_LINES, NEVER_TRACK_INFO_MODE),
    FLOATING_CONTEXT_PRESET: (
        FLOATING_DISPLAY_STYLE,
        CURRENT_NEXT_LYRIC_LINES,
        TRACK_CHANGE_INFO_MODE,
    ),
}


@dataclass(slots=True)
class AppConfig:
    # Seluruh konfigurasi aplikasi yang dibaca dari / ditulis ke .env.
    playback_source: str
    spotify_client_id: str
    spotify_client_secret: str
    spotify_redirect_uri: str
    poll_interval_ms: int = 1000
    lrclib_enabled: bool = True
    auto_save_fetched_lrc: bool = True
    lyric_offset_ms: int = 0
    overlay_bg_color: str = "#0A0A0AEB"
    overlay_text_color: str = "#F4F4F4"
    lyric_text_color: str = "#F4F4F4"
    lyric_glow_color: str = "#66CCFFFF"
    lyric_toggle_color: str = "#1A1A1A"
    lyric_font_family: str = "Segoe UI"
    lyric_font_size: int = 11
    text_alignment: str = "left"
    display_style: str = CARD_DISPLAY_STYLE
    placement: str = "free"
    placement_screen: str = ""
    settings_theme: str = "midnight"
    taskbar_manual: bool = False
    taskbar_width: int = 620
    taskbar_left: int = 5
    taskbar_bottom: int = 5
    lyric_lines: str = SINGLE_LYRIC_LINES
    track_info_mode: str = TRACK_CHANGE_INFO_MODE
    show_album_cover: bool = False
    floating_cover_mode: str = ALWAYS_FLOATING_COVER_MODE
    track_info_gap_px: int = 4
    overlay_corner_radius: int = 30
    show_settings_button: bool = True
    show_hide_button: bool = True
    hover_buttons_enabled: bool = False
    autostart_enabled: bool = False
    autostart_start_hidden: bool = False
    cinematic_enabled: bool = False
    cinematic_options: dict = field(default_factory=lambda: dict(DEFAULTS))


def default_config() -> AppConfig:
    # Nilai default dipakai saat .env belum ada.
    return AppConfig(
        playback_source=WINDOWS_PLAYBACK_SOURCE,
        spotify_client_id="",
        spotify_client_secret="",
        spotify_redirect_uri="http://127.0.0.1:8888/callback",
        poll_interval_ms=1000,
        lrclib_enabled=True,
        auto_save_fetched_lrc=True,
        lyric_offset_ms=0,
        overlay_bg_color="#0A0A0AEB",
        overlay_text_color="#F4F4F4",
        lyric_text_color="#F4F4F4",
        lyric_glow_color="#66CCFFFF",
        lyric_toggle_color="#1A1A1A",
        lyric_font_family="Segoe UI",
        lyric_font_size=11,
        text_alignment="left",
        display_style=CARD_DISPLAY_STYLE,
        lyric_lines=SINGLE_LYRIC_LINES,
        track_info_mode=TRACK_CHANGE_INFO_MODE,
        show_album_cover=False,
        floating_cover_mode=ALWAYS_FLOATING_COVER_MODE,
        track_info_gap_px=4,
        overlay_corner_radius=30,
        show_settings_button=True,
        show_hide_button=True,
        hover_buttons_enabled=False,
        autostart_enabled=False,
        autostart_start_hidden=False,
    )


def _normalize_placement(value: str) -> str:
    value = value.strip().lower()
    return value if value in {"free", "top", "taskbar_left"} else "free"


def load_config() -> AppConfig:
    # Prioritas utama adalah .env di folder runtime/app data.
    # Jika belum ada, fallback ke .env di base directory.
    if ENV_FILE.exists():
        load_dotenv(ENV_FILE, override=True, interpolate=False)
    elif FALLBACK_ENV_FILE.exists():
        load_dotenv(FALLBACK_ENV_FILE, override=True, interpolate=False)

    # Semua nilai environment dikonversi ke AppConfig agar mudah dipakai modul lain.
    return AppConfig(
        playback_source=_normalize_playback_source(
            os.getenv("PLAYBACK_SOURCE", WINDOWS_PLAYBACK_SOURCE).strip().lower()
        ),
        spotify_client_id=os.getenv("SPOTIFY_CLIENT_ID", "").strip(),
        spotify_client_secret=os.getenv("SPOTIFY_CLIENT_SECRET", "").strip(),
        spotify_redirect_uri=os.getenv(
            "SPOTIFY_REDIRECT_URI",
            "http://127.0.0.1:8888/callback",
        ).strip(),
        poll_interval_ms=_parse_int(os.getenv("POLL_INTERVAL_MS"), default=1000, minimum=250, maximum=60000),
        lrclib_enabled=os.getenv("LRCLIB_ENABLED", "true").lower() == "true",
        auto_save_fetched_lrc=os.getenv("AUTO_SAVE_FETCHED_LRC", "true").lower() == "true",
        lyric_offset_ms=_parse_int(os.getenv("LYRIC_OFFSET_MS"), default=0, minimum=-60000, maximum=60000),
        overlay_bg_color=os.getenv("OVERLAY_BG_COLOR", "#0A0A0AEB").strip() or "#0A0A0AEB",
        overlay_text_color=os.getenv("OVERLAY_TEXT_COLOR", "#F4F4F4").strip() or "#F4F4F4",
        lyric_text_color=os.getenv("LYRIC_TEXT_COLOR", "#F4F4F4").strip() or "#F4F4F4",
        lyric_glow_color=os.getenv("LYRIC_GLOW_COLOR", "#66CCFFFF").strip() or "#66CCFFFF",
        lyric_toggle_color=os.getenv("LYRIC_TOGGLE_COLOR", "#1A1A1A").strip() or "#1A1A1A",
        lyric_font_family=os.getenv("LYRIC_FONT_FAMILY", "Segoe UI").strip() or "Segoe UI",
        lyric_font_size=_parse_int(os.getenv("LYRIC_FONT_SIZE"), default=11, minimum=8, maximum=48),
        text_alignment=_normalize_text_alignment(os.getenv("TEXT_ALIGNMENT", "left")),
        display_style=_normalize_display_style(os.getenv("DISPLAY_STYLE", CARD_DISPLAY_STYLE)),
        placement=_normalize_placement(os.getenv("OVERLAY_PLACEMENT", "free")),
        placement_screen=os.getenv("OVERLAY_PLACEMENT_SCREEN", "").strip(),
        settings_theme=normalize_theme(os.getenv("SETTINGS_THEME", "midnight").strip()),
        taskbar_manual=os.getenv("TASKBAR_MANUAL", "false").lower() == "true",
        taskbar_width=_parse_int(os.getenv("TASKBAR_WIDTH"), default=620, minimum=96, maximum=1200),
        taskbar_left=_parse_int(os.getenv("TASKBAR_LEFT"), default=5, minimum=0, maximum=8000),
        taskbar_bottom=_parse_int(os.getenv("TASKBAR_BOTTOM"), default=5, minimum=0, maximum=2000),
        lyric_lines=_normalize_lyric_lines(os.getenv("LYRIC_LINES", SINGLE_LYRIC_LINES)),
        track_info_mode=_normalize_track_info_mode(
            os.getenv("TRACK_INFO_MODE", TRACK_CHANGE_INFO_MODE)
        ),
        show_album_cover=os.getenv("SHOW_ALBUM_COVER", "false").lower() == "true",
        floating_cover_mode=_normalize_floating_cover_mode(
            os.getenv("FLOATING_COVER_MODE", ALWAYS_FLOATING_COVER_MODE)
        ),
        track_info_gap_px=_parse_int(
            os.getenv("TRACK_INFO_GAP_PX"),
            default=4,
            minimum=0,
            maximum=24,
        ),
        overlay_corner_radius=_parse_int(os.getenv("OVERLAY_CORNER_RADIUS"), default=30, minimum=0, maximum=40),
        show_settings_button=os.getenv("SHOW_SETTINGS_BUTTON", "true").lower() == "true",
        show_hide_button=os.getenv("SHOW_HIDE_BUTTON", "true").lower() == "true",
        hover_buttons_enabled=os.getenv("HOVER_BUTTONS_ENABLED", "false").lower() == "true",
        autostart_enabled=os.getenv("AUTOSTART_ENABLED", "false").lower() == "true",
        autostart_start_hidden=os.getenv("AUTOSTART_START_HIDDEN", "false").lower() == "true",
        cinematic_enabled=os.getenv("CINEMATIC_ENABLED", "false").lower() == "true",
        cinematic_options=decode_options(os.getenv("CINEMATIC_OPTIONS", "{}")),
    )


def ensure_directories() -> None:
    # Pastikan semua folder runtime tersedia sebelum aplikasi berjalan.
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    LRC_DIR.mkdir(parents=True, exist_ok=True)
    FETCHED_LRC_DIR.mkdir(parents=True, exist_ok=True)


def ensure_env_file() -> None:
    # Jika file config sudah ada, tidak perlu membuat ulang.
    if ENV_FILE.exists():
        return

    # Saat development, salin .env dari base directory jika tersedia.
    if FALLBACK_ENV_FILE.exists() and FALLBACK_ENV_FILE != ENV_FILE:
        ENV_FILE.write_text(FALLBACK_ENV_FILE.read_text(encoding="utf-8"), encoding="utf-8")
        return

    # Jika tidak ada sumber config sama sekali, buat file dengan nilai default.
    save_config(default_config())


def _normalize_playback_source(value: str) -> str:
    normalized = (value or "").strip().lower()
    if normalized in PLAYBACK_SOURCES:
        return normalized
    return WINDOWS_PLAYBACK_SOURCE


def _normalize_text_alignment(value: str) -> str:
    normalized = (value or "").strip().lower()
    if normalized in TEXT_ALIGNMENTS:
        return normalized
    return "left"


def _normalize_display_style(value: str) -> str:
    normalized = (value or "").strip().lower()
    if normalized in DISPLAY_STYLES:
        return normalized
    return CARD_DISPLAY_STYLE


def _normalize_lyric_lines(value: str) -> str:
    normalized = (value or "").strip().lower()
    if normalized in LYRIC_LINES_MODES:
        return normalized
    return SINGLE_LYRIC_LINES


def _normalize_track_info_mode(value: str) -> str:
    normalized = (value or "").strip().lower()
    if normalized in TRACK_INFO_MODES:
        return normalized
    return TRACK_CHANGE_INFO_MODE


def _normalize_floating_cover_mode(value: str) -> str:
    normalized = (value or "").strip().lower()
    if normalized in FLOATING_COVER_MODES:
        return normalized
    return ALWAYS_FLOATING_COVER_MODE


def _parse_int(value: str | None, *, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int((value or "").strip())
    except ValueError:
        parsed = default
    return max(minimum, min(maximum, parsed))


def display_preset_for(config: AppConfig) -> str:
    values = (
        _normalize_display_style(config.display_style),
        _normalize_lyric_lines(config.lyric_lines),
        _normalize_track_info_mode(config.track_info_mode),
    )
    for preset, preset_values in DISPLAY_PRESETS.items():
        if values == preset_values:
            return preset
    return CUSTOM_DISPLAY_PRESET


def display_preset_values(preset: str) -> tuple[str, str, str] | None:
    return DISPLAY_PRESETS.get((preset or "").strip().lower())


def _format_env_value(value: str) -> str:
    clean = (value or "").replace("\r", " ").replace("\n", " ")
    if not clean:
        return ""
    needs_quote = (
        clean != clean.strip()
        or clean[0] in ("'", '"')
        or any(ch in clean for ch in ("#", "$", "'", '"'))
    )
    if not needs_quote:
        return clean
    escaped = clean.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def _format_color_value(value: str) -> str:
    clean = (value or "").strip().replace("\r", "").replace("\n", "")
    if any(ch in clean for ch in (" ", "'", '"', "$")):
        return _format_env_value(clean)
    return clean


def save_config(config: AppConfig) -> None:
    # Simpan ulang seluruh konfigurasi ke format .env sederhana key=value secara atomik.
    lines = [
        f"PLAYBACK_SOURCE={_normalize_playback_source(config.playback_source)}",
        f"SPOTIFY_CLIENT_ID={_format_env_value(config.spotify_client_id)}",
        f"SPOTIFY_CLIENT_SECRET={_format_env_value(config.spotify_client_secret)}",
        f"SPOTIFY_REDIRECT_URI={_format_env_value(config.spotify_redirect_uri)}",
        f"POLL_INTERVAL_MS={max(250, min(60000, config.poll_interval_ms))}",
        f"LRCLIB_ENABLED={'true' if config.lrclib_enabled else 'false'}",
        f"AUTO_SAVE_FETCHED_LRC={'true' if config.auto_save_fetched_lrc else 'false'}",
        f"LYRIC_OFFSET_MS={max(-60000, min(60000, config.lyric_offset_ms))}",
        f"OVERLAY_BG_COLOR={_format_color_value(config.overlay_bg_color)}",
        f"OVERLAY_TEXT_COLOR={_format_color_value(config.overlay_text_color)}",
        f"LYRIC_TEXT_COLOR={_format_color_value(config.lyric_text_color)}",
        f"LYRIC_GLOW_COLOR={_format_color_value(config.lyric_glow_color)}",
        f"LYRIC_TOGGLE_COLOR={_format_color_value(config.lyric_toggle_color)}",
        f"LYRIC_FONT_FAMILY={_format_env_value(config.lyric_font_family)}",
        f"LYRIC_FONT_SIZE={max(8, min(48, config.lyric_font_size))}",
        f"TEXT_ALIGNMENT={_normalize_text_alignment(config.text_alignment)}",
        f"DISPLAY_STYLE={_normalize_display_style(config.display_style)}",
        f"OVERLAY_PLACEMENT={_normalize_placement(config.placement)}",
        f"OVERLAY_PLACEMENT_SCREEN={_format_env_value(config.placement_screen)}",
        f"SETTINGS_THEME={normalize_theme(config.settings_theme)}",
        f"TASKBAR_MANUAL={str(config.taskbar_manual).lower()}",
        f"TASKBAR_WIDTH={max(96, min(1200, config.taskbar_width))}",
        f"TASKBAR_LEFT={max(0, min(8000, config.taskbar_left))}",
        f"TASKBAR_BOTTOM={max(0, min(2000, config.taskbar_bottom))}",
        f"LYRIC_LINES={_normalize_lyric_lines(config.lyric_lines)}",
        f"TRACK_INFO_MODE={_normalize_track_info_mode(config.track_info_mode)}",
        f"SHOW_ALBUM_COVER={'true' if config.show_album_cover else 'false'}",
        f"FLOATING_COVER_MODE={_normalize_floating_cover_mode(config.floating_cover_mode)}",
        f"TRACK_INFO_GAP_PX={max(0, min(24, config.track_info_gap_px))}",
        f"OVERLAY_CORNER_RADIUS={max(0, min(40, config.overlay_corner_radius))}",
        f"SHOW_SETTINGS_BUTTON={'true' if config.show_settings_button else 'false'}",
        f"SHOW_HIDE_BUTTON={'true' if config.show_hide_button else 'false'}",
        f"HOVER_BUTTONS_ENABLED={'true' if config.hover_buttons_enabled else 'false'}",
        f"AUTOSTART_ENABLED={'true' if config.autostart_enabled else 'false'}",
        f"AUTOSTART_START_HIDDEN={'true' if config.autostart_start_hidden else 'false'}",
        f"CINEMATIC_ENABLED={'true' if config.cinematic_enabled else 'false'}",
        f"CINEMATIC_OPTIONS='{encode_options(config.cinematic_options)}'",
    ]
    payload = "\n".join(lines) + "\n"
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".env.", suffix=".tmp", dir=str(ENV_FILE.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, ENV_FILE)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
