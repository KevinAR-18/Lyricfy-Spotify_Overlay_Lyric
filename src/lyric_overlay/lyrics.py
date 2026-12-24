from __future__ import annotations

import codecs
import locale
import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING

from .config import FETCHED_LRC_DIR, LRC_DIR
from .models import LyricLine, LyricsData

if TYPE_CHECKING:
    import requests


TIMESTAMP_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_SANITIZE_RE = re.compile(r'[<>:"/\\|?*]')
_NON_WORD_RE = re.compile(r"[^\w\s]+")
_ARTIST_SPLIT_RE = re.compile(
    r"\s*(?:,|&|\+|;|\bfeat\.?\b|\bfeaturing\b|\bwith\b|/)\s*",
    flags=re.IGNORECASE,
)
LRCLIB_TIMEOUT_SECONDS = 5
LOCAL_LRC_SEPARATOR = " - "
_NOT_FOUND_TTL_SECONDS = 600.0
_MAX_NOT_FOUND_ENTRIES = 128


def sanitize_filename(value: str) -> str:
    return _SANITIZE_RE.sub("", value).strip()


def normalize_match_text(value: str) -> str:
    normalized = value.casefold()
    normalized = _NON_WORD_RE.sub(" ", normalized)
    return " ".join(normalized.split())


def artist_parts(value: str) -> set[str]:
    parts = _ARTIST_SPLIT_RE.split(value)
    return {normalized for part in parts if (normalized := normalize_match_text(part))}


def debug_log(message: str) -> None:
    del message


def read_lrc_text(path: Path) -> str:
    data = path.read_bytes()
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Older LRC editors save in the Windows ANSI code page.
        return data.decode(locale.getencoding(), errors="replace")


def parse_lrc(text: str, source: str) -> LyricsData:
    lines: list[LyricLine] = []

    for raw_line in text.splitlines():
        matches = list(TIMESTAMP_RE.finditer(raw_line))
        if not matches:
            continue

        lyric_text = TIMESTAMP_RE.sub("", raw_line).strip()
        if not lyric_text:
            continue

        for match in matches:
            minutes = int(match.group(1))
            seconds = int(match.group(2))
            fraction = match.group(3) or "0"
            milliseconds = int(fraction.ljust(3, "0")[:3])
            timestamp_ms = (minutes * 60 * 1000) + (seconds * 1000) + milliseconds
            lines.append(LyricLine(timestamp_ms=timestamp_ms, text=lyric_text))

    lines.sort(key=lambda line: line.timestamp_ms)
    return LyricsData(source=source, lines=lines)


class LyricsRepository:
    def __init__(
        self,
        lrclib_enabled: bool = True,
        auto_save_fetched_lrc: bool = True,
        max_entries: int = 64,
    ) -> None:
        self.lrclib_enabled = lrclib_enabled
        self.auto_save_fetched_lrc = auto_save_fetched_lrc
        self._session_instance: requests.Session | None = None
        self.max_entries = max(1, max_entries)
        self._cache: OrderedDict[tuple[str, str, int], LyricsData] = OrderedDict()
        self._not_found_cache: OrderedDict[tuple[str, str, int], float] = OrderedDict()
        self._local_index: dict[str, list[tuple[str, Path]]] | None = None
        self._local_index_stamp: tuple[tuple[str, bool, int], ...] | None = None
        self._lock = threading.Lock()
        self._index_lock = threading.Lock()

    @property
    def _session(self) -> requests.Session:
        with self._lock:
            if self._session_instance is None:
                import requests

                session = requests.Session()
                session.headers.update({"User-Agent": "lyric-overlay-starter/1.0"})
                self._session_instance = session
            return self._session_instance

    def get_lyrics(self, artist: str, title: str, duration_ms: int) -> LyricsData:
        cache_key = self._cache_key(artist=artist, title=title, duration_ms=duration_ms)
        with self._lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                self._cache.move_to_end(cache_key)
                return cached

        local = self._load_local_lrc(artist=artist, title=title)
        if not local.is_empty:
            self._store_cache(cache_key, local)
            return local

        if self.lrclib_enabled:
            if self._is_negative_cached(cache_key):
                return LyricsData(source="none", lines=[], retryable=False)

            remote, definitive_miss = self._load_lrclib(
                artist=artist,
                title=title,
                duration_ms=duration_ms,
            )
            if not remote.is_empty:
                self._store_cache(cache_key, remote)
                return remote
            if definitive_miss:
                self._store_negative_cache(cache_key)
                return LyricsData(source="none", lines=[], retryable=False)
            return LyricsData(source="none", lines=[], retryable=True)

        return LyricsData(source="none", lines=[], retryable=False)

    def _store_cache(self, cache_key: tuple[str, str, int], lyrics: LyricsData) -> None:
        with self._lock:
            self._cache[cache_key] = lyrics
            self._cache.move_to_end(cache_key)
            self._not_found_cache.pop(cache_key, None)
            while len(self._cache) > self.max_entries:
                self._cache.popitem(last=False)

    def _is_negative_cached(self, cache_key: tuple[str, str, int]) -> bool:
        now = time.monotonic()
        with self._lock:
            expires_at = self._not_found_cache.get(cache_key)
            if expires_at is None:
                return False
            if now >= expires_at:
                self._not_found_cache.pop(cache_key, None)
                return False
            self._not_found_cache.move_to_end(cache_key)
            return True

    def _store_negative_cache(self, cache_key: tuple[str, str, int]) -> None:
        with self._lock:
            self._not_found_cache[cache_key] = time.monotonic() + _NOT_FOUND_TTL_SECONDS
            self._not_found_cache.move_to_end(cache_key)
            while len(self._not_found_cache) > _MAX_NOT_FOUND_ENTRIES:
                self._not_found_cache.popitem(last=False)

    def close(self) -> None:
        with self._lock:
            self._cache.clear()
            self._not_found_cache.clear()
            session = self._session_instance
            self._session_instance = None
        if session is not None:
            session.close()
        with self._index_lock:
            self._local_index = None
            self._local_index_stamp = None

    def _cache_key(self, artist: str, title: str, duration_ms: int) -> tuple[str, str, int]:
        normalized_artist = " ".join(artist.casefold().split())
        normalized_title = " ".join(title.casefold().split())
        normalized_duration = round(duration_ms / 1000)
        return normalized_artist, normalized_title, normalized_duration

    def _exact_local_lrc_paths(self, artist: str, title: str) -> tuple[Path, Path]:
        filename = f"{sanitize_filename(artist)} - {sanitize_filename(title)}.lrc"
        return (LRC_DIR / filename, FETCHED_LRC_DIR / filename)

    def _load_local_lrc(self, artist: str, title: str) -> LyricsData:
        # O(1) exact-filename fast path avoids scanning thousands of files.
        for path in self._exact_local_lrc_paths(artist=artist, title=title):
            if not path.is_file():
                continue
            try:
                return parse_lrc(read_lrc_text(path), source=f"local:{path.name}")
            except OSError:
                continue

        for path in self._matching_local_lrc_paths(artist=artist, title=title):
            if not path.is_file():
                continue
            try:
                return parse_lrc(read_lrc_text(path), source=f"local:{path.name}")
            except OSError:
                continue
        return LyricsData(source="local", lines=[])

    def _load_lrclib(self, artist: str, title: str, duration_ms: int) -> tuple[LyricsData, bool]:
        import requests

        duration_seconds = round(duration_ms / 1000)
        if duration_seconds <= 0:
            # The exact lookup matches on duration, so it cannot work yet.
            return self._search_lrclib(artist=artist, title=title, duration_seconds=0)
        try:
            response = self._session.get(
                "https://lrclib.net/api/get",
                params={
                    "artist_name": artist,
                    "track_name": title,
                    "duration": duration_seconds,
                },
                timeout=LRCLIB_TIMEOUT_SECONDS,
            )
            if response.status_code == 404:
                return self._search_lrclib(
                    artist=artist,
                    title=title,
                    duration_seconds=duration_seconds,
                )
            if response.status_code != 200:
                return LyricsData(source="lrclib", lines=[]), False

            data = response.json()
            synced = data.get("syncedLyrics") or ""
            if not synced.strip():
                return self._search_lrclib(
                    artist=artist,
                    title=title,
                    duration_seconds=duration_seconds,
                )

            lyrics = parse_lrc(synced, source="lrclib")
            if not lyrics.is_empty and self.auto_save_fetched_lrc:
                self._save_fetched_lrc(artist=artist, title=title, text=synced)
            return lyrics, False
        except (requests.RequestException, ValueError):
            # Do not hammer the same host with /api/search on network/timeout errors.
            return LyricsData(source="lrclib", lines=[]), False

    def _search_lrclib(
        self,
        artist: str,
        title: str,
        duration_seconds: int,
    ) -> tuple[LyricsData, bool]:
        import requests

        try:
            response = self._session.get(
                "https://lrclib.net/api/search",
                params={
                    "artist_name": artist,
                    "track_name": title,
                },
                timeout=LRCLIB_TIMEOUT_SECONDS,
            )
            if response.status_code != 200:
                return LyricsData(source="lrclib", lines=[]), False

            results = response.json()
            if not isinstance(results, list):
                return LyricsData(source="lrclib", lines=[]), False

            for item in results:
                synced = (item.get("syncedLyrics") or "").strip()
                if not synced:
                    continue

                item_artist = str(item.get("artistName") or "")
                item_title = str(item.get("trackName") or item.get("name") or "")
                if not self._lrclib_result_matches(
                    requested_artist=artist,
                    requested_title=title,
                    item_artist=item_artist,
                    item_title=item_title,
                ):
                    continue
                item_duration = item.get("duration")
                try:
                    item_duration_seconds = int(round(float(item_duration)))
                except (TypeError, ValueError):
                    item_duration_seconds = 0

                if (
                    duration_seconds > 0
                    and item_duration_seconds
                    and abs(item_duration_seconds - duration_seconds) > 2
                ):
                    continue

                lyrics = parse_lrc(synced, source="lrclib")
                # Without a known duration this may be another version of the song,
                # so do not persist it as the preferred local file.
                if not lyrics.is_empty and self.auto_save_fetched_lrc and duration_seconds > 0:
                    self._save_fetched_lrc(artist=artist, title=title, text=synced)
                return lyrics, False
        except (requests.RequestException, ValueError):
            return LyricsData(source="lrclib", lines=[]), False

        return LyricsData(source="lrclib", lines=[]), True

    @staticmethod
    def _lrclib_result_matches(
        requested_artist: str,
        requested_title: str,
        item_artist: str,
        item_title: str,
    ) -> bool:
        if normalize_match_text(item_title) != normalize_match_text(requested_title):
            return False

        normalized_requested_artist = normalize_match_text(requested_artist)
        normalized_item_artist = normalize_match_text(item_artist)
        if normalized_requested_artist == normalized_item_artist:
            return True

        requested_parts = artist_parts(requested_artist)
        item_parts = artist_parts(item_artist)
        if requested_parts and item_parts and requested_parts & item_parts:
            return True

        if normalized_requested_artist and normalized_item_artist:
            return (
                normalized_requested_artist in normalized_item_artist
                or normalized_item_artist in normalized_requested_artist
            )

        return False

    def set_lrclib_enabled(self, enabled: bool) -> None:
        self.lrclib_enabled = enabled
        if enabled:
            with self._lock:
                self._not_found_cache.clear()

    def set_auto_save_fetched_lrc(self, enabled: bool) -> None:
        self.auto_save_fetched_lrc = enabled

    def clear_downloaded_cache(self) -> int:
        removed = 0
        for path in FETCHED_LRC_DIR.glob("*.lrc"):
            try:
                path.unlink()
                removed += 1
            except OSError:
                continue
        with self._lock:
            self._cache.clear()
            self._not_found_cache.clear()
        self._invalidate_local_index()
        return removed

    def _invalidate_local_index(self) -> None:
        with self._index_lock:
            self._local_index = None
            self._local_index_stamp = None

    @staticmethod
    def _directory_stamp() -> tuple[tuple[str, bool, int], ...]:
        stamps: list[tuple[str, bool, int]] = []
        for directory in (LRC_DIR, FETCHED_LRC_DIR):
            try:
                st = directory.stat()
                stamps.append((str(directory), True, st.st_mtime_ns))
            except OSError:
                stamps.append((str(directory), False, 0))
        return tuple(stamps)

    def _get_local_index(self) -> dict[str, list[tuple[str, Path]]]:
        stamp = self._directory_stamp()
        with self._index_lock:
            if self._local_index is not None and self._local_index_stamp == stamp:
                return self._local_index

        index: dict[str, list[tuple[str, Path]]] = {}
        seen_paths: set[str] = set()
        for directory in (LRC_DIR, FETCHED_LRC_DIR):
            try:
                with os.scandir(directory) as entries:
                    for entry in entries:
                        name = entry.name
                        if not name.lower().endswith(".lrc"):
                            continue
                        stem = name[:-4]
                        if LOCAL_LRC_SEPARATOR not in stem:
                            continue
                        norm_path = os.path.normcase(os.path.abspath(entry.path))
                        if norm_path in seen_paths:
                            continue
                        seen_paths.add(norm_path)
                        file_artist, file_title = stem.split(LOCAL_LRC_SEPARATOR, 1)
                        normalized_title = normalize_match_text(file_title)
                        if not normalized_title:
                            continue
                        index.setdefault(normalized_title, []).append((file_artist, Path(entry.path)))
            except OSError:
                continue

        with self._index_lock:
            self._local_index = index
            self._local_index_stamp = stamp
        return index

    def _local_lrc_paths(self, artist: str, title: str) -> list[Path]:
        exact_paths = list(self._exact_local_lrc_paths(artist=artist, title=title))
        paths = list(exact_paths)
        seen = {os.path.normcase(os.path.abspath(path)) for path in exact_paths if path.exists()}

        for path in self._matching_local_lrc_paths(artist=artist, title=title):
            resolved = os.path.normcase(os.path.abspath(path))
            if resolved in seen:
                continue
            paths.append(path)
            seen.add(resolved)

        return paths

    def _matching_local_lrc_paths(self, artist: str, title: str) -> list[Path]:
        requested_title = normalize_match_text(title)
        if not requested_title:
            return []

        candidates = self._get_local_index().get(requested_title)
        if not candidates:
            return []

        requested_artist = normalize_match_text(artist)
        requested_artist_parts = artist_parts(artist)
        matches: list[tuple[int, str, Path]] = []

        for file_artist, path in candidates:
            normalized_file_artist = normalize_match_text(file_artist)
            score = self._local_lrc_match_score(
                requested_artist=requested_artist,
                requested_artist_parts=requested_artist_parts,
                requested_title=requested_title,
                file_artist=normalized_file_artist,
                file_artist_parts=artist_parts(file_artist),
                file_title=requested_title,
            )
            if score <= 0:
                continue
            matches.append((score, path.name.casefold(), path))

        matches.sort(key=lambda match: (-match[0], match[1]))
        return [path for _, _, path in matches]

    @staticmethod
    def _local_lrc_match_score(
        requested_artist: str,
        requested_artist_parts: set[str],
        requested_title: str,
        file_artist: str,
        file_artist_parts: set[str],
        file_title: str,
    ) -> int:
        if requested_title != file_title:
            return 0

        if requested_artist == file_artist:
            return 100

        if requested_artist and file_artist:
            if requested_artist in file_artist or file_artist in requested_artist:
                return 90

        if requested_artist_parts and file_artist_parts and requested_artist_parts & file_artist_parts:
            return 80

        return 0

    def _save_fetched_lrc(self, artist: str, title: str, text: str) -> None:
        path = FETCHED_LRC_DIR / f"{sanitize_filename(artist)} - {sanitize_filename(title)}.lrc"
        try:
            path.write_text(text.strip() + "\n", encoding="utf-8")
        except OSError:
            return
        self._invalidate_local_index()
