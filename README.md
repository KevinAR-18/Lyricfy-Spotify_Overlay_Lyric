# Lyricfy

Lyricfy is a lightweight Windows lyric overlay for Spotify built with Python and PySide6. It reads the current track from the local Windows media session by default, syncs lyrics using local `.lrc` files or LRCLIB, and shows them in a compact always-on-top overlay.

[Latest release](https://github.com/KevinAR-18/Lyricfy-Spotify_Overlay_Lyric/releases/latest)

**Updates:** Lyricfy checks for new stable releases in the background. You can also select **Check for Updates…** from the system tray menu. When an update is available, choose whether to download and start the installer; the installer wizard and Windows permission prompt may require your input. Lyricfy verifies the signed update manifest and installer checksum before launching it. Users on v1.6.1 or older need to install a newer version manually once to get this feature.

Maintainers: see [RELEASE_GUIDE.md](RELEASE_GUIDE.md) for signing and publishing updates.

## Preview

See synced lyrics in action while Spotify plays, with three placement options to fit your desktop and an in-app Settings panel.

### Free Floating

Move the lyric card wherever you like.

![Animated preview of the Free Floating lyric card](assets/screenshots/free-floating.gif)

### Taskbar Left

Keep lyrics and optional album artwork visible beside the taskbar.

![Animated preview of Lyricfy showing synced lyrics in the Windows taskbar](assets/screenshots/taskbar-left.gif)

<details>
<summary>View a still screenshot</summary>

![Lyricfy's Taskbar Left overlay showing album artwork and an active lyric](assets/screenshots/taskbar-left.png)

</details>

### Settings

Five tabs for startup and placement, playback, appearance, Cinematic style, and lyrics.


|                               General                               |                              Playback                              |                               Appearance                               |
| :--------------------------------------------------------------------: | :------------------------------------------------------------------: | :----------------------------------------------------------------------: |
|   ![General settings tab](assets/screenshots/settings-general.png)   | ![Playback settings tab](assets/screenshots/settings-playback.png) | ![Appearance settings tab](assets/screenshots/settings-appearance.png) |
|                            **Cinematic**                            |                             **Lyrics**                             |                                                                        |
| ![Cinematic settings tab](assets/screenshots/settings-cinematic.png) |   ![Lyrics settings tab](assets/screenshots/settings-lyrics.png)   |                                                                        |

## Features

- Optional Cinematic lyric readability toggle with adaptive dark backdrops, improved text contrast, and soft shadows; off by default, with live preview and saved preferences
- Reads the currently playing track from Spotify
- Displays synced lyrics using Spotify playback progress
- Checks local `.lrc` files first, then falls back to LRCLIB
- Caches fetched LRCLIB lyrics as local `.lrc` files for future playback
- Reuses downloaded lyric cache across app restarts
- Batch-downloads `.lrc` files for Spotify liked songs and playlists with read-only API access
- Retries lyric lookup automatically when a new track does not resolve on the first attempt
- Compact frameless overlay that stays on top
- Independent solid Settings palettes: Midnight (default), Graphite, Warm Dark, and Light; lyric overlay colors and transparency remain unchanged
- Placement options: Free Floating, Top Dock, and Taskbar Left (over the taskbar before Start), with a selectable monitor. Taskbar lyrics wrap upward from a fixed bottom-left anchor. If Start detection fails, adjustable manual bounds keep the overlay visible; adjust the width and insets to avoid Windows controls.
- Taskbar Left Auto fills the detected free area without a fixed width cap. Manual/fallback width defaults to 620 logical pixels; existing saved widths are preserved. Optional 48 × 48 px album artwork stays visible at the bottom left, including during active lyrics. Windows UI Automation is queried in the background when native Start detection is unavailable.
- In Classic Taskbar Left, a `⏸ Paused` badge appears above the last lyric or the title and artist when playback is paused. It disappears on resume or when the playback session ends.
- When lyrics are unavailable, track title and artist appear together on one line alongside optional album artwork
- Three display presets: `Card Default`, `Floating Minimal`, and `Floating Context`
- Optional smaller next lyric below the active lyric
- Optional album artwork in Card and Floating modes, with automatic lyric-only fallback
- Floating artwork can stay visible or appear only when the overlay is hovered
- Configurable title and artist spacing below the lyric block
- Custom overlay corner radius from 0 to 40px
- Track information visibility options: on track change, always, or never
- Hover controls that respect individual Settings and Hide button preferences
- Smooth draggable overlay with stable positioning during lyric, artwork, hover, and monitor changes
- Small overlay position adjustments are accepted without snapping back to the previous position
- Compact Card and Floating overlays can sit partially beyond the left or right screen edge while keeping a 40px recovery area visible
- System tray controls for show, hide, settings, and exit
- Background checks for stable updates, plus **Check for Updates…** in the system tray
- System tray presentation switch between `Classic` and `Cinematic`, plus Windows startup controls
- Five-tab embedded Settings with `Non-API` / `Spotify API` playback selection
- In-app settings for display presets, artwork, Spotify credentials, lyric offset, alignment, font, and colors
- Windows local playback mode by default on startup, without Spotify Developer credentials
- Auto-created `.env` file on first launch
- Separate Spotify token cache for packaged builds
- Automatic `.lrc` cache for lyrics fetched from LRCLIB
- Faster first window open by connecting to Spotify after the overlay is shown
- Displays `Fetching lyrics...` while lyric lookup is still in progress
- `Shift+C` shortcut to toggle between the lyric color and a custom toggle color quickly
- `Shift+S` shortcut to open or close settings quickly
- `Shift+F` shortcut to hide the overlay to tray quickly
- `Ctrl+R` shortcut to reload Spotify connection quickly
- `Shift+H` shortcut to return the overlay to the top-center of its current monitor

## Quick Start

1. Install dependencies and run Lyricfy:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python src\main.py
```

2. Open Spotify desktop and start playback.
3. Lyricfy should detect the current track automatically.

## Requirements

- Windows
- Python 3.11 or newer
- Spotify desktop app running on Windows

## Project Structure

```text
.
|-- assets/
|   `-- lrc/
|-- src/
|   |-- download_spotify_lrc.py
|   |-- main.py
|   `-- lyric_overlay/
|       |-- app_controller.py
|       |-- config.py
|       |-- lyrics.py
|       |-- main.py
|       |-- models.py
|       |-- overlay.py
|       |-- spotify_client.py
|       `-- sync_engine.py
|-- .env.example
|-- build.bat
|-- icon.ico
|-- Lyricfy.spec
|-- requirements.txt
`-- README.md
```

## Cinematic Lyrics

Cinematic Lyrics is an optional Qt Quick presentation designed for filming your
monitor with a phone. It follows the same Spotify playback and synced lyrics as
the classic overlay. Previous, active, and upcoming lyric blocks move together;
long lines wrap at word boundaries within a configurable maximum width.

### Open and customize

1. Run `python src\main.py` and play a song in Spotify.
2. Right-click the Lyricfy tray icon and select **Presentation → Cinematic**, or press
   **Shift+M** while the classic overlay has focus.
3. Hover over the Cinematic window and click **Style**, or press **Shift+S**.
4. Adjust font, size, bold, alignment, individual lyric colors, context opacity,
   maximum text width, padding, spacing, glow, transition duration, and motion.
5. Select a transparent, solid, gradient, or album-colored background. Background
   motion, vignette, title/artist, and album cover can be customized independently.
6. Changes preview immediately. **Save** persists them; **Cancel** restores the
   saved style. Album-colored backgrounds fetch artwork even if the cover is hidden.

The initial Cinematic style is a transparent, always-on-top overlay with warm
white lyrics. Drag its background to move it; drag the bottom-right grip to resize.
**F11** or a double-click toggles fullscreen; **Esc** leaves fullscreen.
**Shift+H** centers the window on its current monitor. **Shift+F** hides it to the
tray. **Classic** or **Shift+M** returns to the classic overlay. Shortcuts act on
the focused window. Tray **Show Overlay**, **Hide Overlay**, and **Snap Home**
follow the selected presentation (**Reset Position** replaces Snap Home in the tray).
**Settings…** opens the shared settings panel; Cinematic **Style** opens its Cinematic tab.

Each wrapped lyric remains one timestamped block. Context fades away if the window
is too short; exceptionally tall active lyrics become scrollable rather than
being truncated or automatically shrunk. Pause holds the active block; seeking
resets the visual position. Repeated text at different timestamps still transitions.
Rendering uses Qt Quick animation timing, independently of Spotify polling; actual
frame rate depends on the GPU, display, and effects selected.

Settings are stored in `.env` as `CINEMATIC_ENABLED` and the JSON-valued
`CINEMATIC_OPTIONS`. The in-app style panel handles validation and serialization.

### Offline preview

Try the visual style without Spotify or changing saved preferences:

```powershell
python src\main.py --cinematic-demo
```

The preview cycles sample Indonesian lines, including long and repeated lyrics.
Use `--demo-seconds 10` to exit automatically, including with a packaged executable:

```powershell
Lyricfy.exe --cinematic-demo --demo-seconds 10
```

`build.bat` includes the QML scene and Qt Quick runtime in the Windows executable.

## Spotify API Mode Setup

1. Open the Spotify Developer Dashboard.
2. Create a new app.
3. Add this redirect URI:

```text
http://127.0.0.1:8888/callback
```

4. Copy the `Client ID` and `Client Secret`.

The batch `.lrc` downloader uses these Spotify read-only scopes:

```text
user-library-read playlist-read-private playlist-read-collaborative
```

These scopes allow Lyricfy to read liked songs and playlists. They do not allow creating, editing, deleting, or adding tracks to playlists.

## Installation

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

## Configuration

Lyricfy loads configuration from `.env`.

In development mode, runtime files stay in the project folder:

```text
.env
.spotify_cache
.downloader.spotify_cache
assets\lrc\
assets\lrc\downloaded\
```

In packaged `.exe` mode, runtime files are stored in:

```text
%APPDATA%\Lyricfy\
```

If no `.env` exists yet, Lyricfy creates one automatically with these defaults:

```env
PLAYBACK_SOURCE=windows
SPOTIFY_CLIENT_ID=
SPOTIFY_CLIENT_SECRET=
SPOTIFY_REDIRECT_URI=http://127.0.0.1:8888/callback
POLL_INTERVAL_MS=1000
LRCLIB_ENABLED=true
AUTO_SAVE_FETCHED_LRC=true
LYRIC_OFFSET_MS=0
OVERLAY_BG_COLOR=#0A0A0AEB
OVERLAY_TEXT_COLOR=#F4F4F4
LYRIC_TEXT_COLOR=#F4F4F4
LYRIC_GLOW_COLOR=#66CCFFFF
LYRIC_TOGGLE_COLOR=#1A1A1A
LYRIC_FONT_FAMILY=Segoe UI
LYRIC_FONT_SIZE=11
TEXT_ALIGNMENT=left
DISPLAY_STYLE=card
LYRIC_LINES=single
TRACK_INFO_MODE=track_change
SHOW_ALBUM_COVER=false
FLOATING_COVER_MODE=always
TRACK_INFO_GAP_PX=4
OVERLAY_CORNER_RADIUS=30
SHOW_SETTINGS_BUTTON=true
SHOW_HIDE_BUTTON=true
HOVER_BUTTONS_ENABLED=false
AUTOSTART_ENABLED=false
AUTOSTART_START_HIDDEN=false
```

Important runtime files:

- `.env`
- `.spotify_cache` (app login)
- `.downloader.spotify_cache` (batch downloader login)
- `assets\lrc\`
- `assets\lrc\downloaded\`

## Run

Start the app with:

```powershell
python src\main.py
```

Do not run internal module files directly.

## Spotify Library LRC Downloader

Lyricfy includes a separate CLI tool for downloading synced `.lrc` files from LRCLIB based on your Spotify liked songs and playlists.

Run a small test first:

```powershell
python src\download_spotify_lrc.py --limit 5
```

Download for all readable liked songs and playlists:

```powershell
python src\download_spotify_lrc.py
```

Useful options:

```powershell
python src\download_spotify_lrc.py --source liked
python src\download_spotify_lrc.py --source playlists
python src\download_spotify_lrc.py --limit 50
python src\download_spotify_lrc.py --no-report
```

The downloader:

- Reads Spotify data only; it does not modify your account or playlists
- Deduplicates songs by Spotify track ID
- Skips `.lrc` files that already exist
- Saves downloaded files to `assets\lrc\downloaded\`
- Writes a JSON report to `assets\lrc\downloaded\lrc_download_report.json` by default

The downloader keeps its Spotify login in `.downloader.spotify_cache`, separate from the app, because it needs different scopes. It asks you to log in the first time you run it.

## Settings Panel

Settings stays inside the existing overlay and provides five scrollable tabs:


| Tab        | Controls                                                                                                                            |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------- |
| General    | Windows startup and initial visibility, Settings/Hide buttons, hover controls, shortcut guide, version                              |
| Playback   | Non-API / Spotify API, Client ID, masked Client Secret with Show/Hide, redirect URI, connection status, reconnect, polling interval |
| Appearance | Classic / Cinematic presentation, Classic presets and layout, typography, color pickers, artwork, spacing and corner radius         |
| Cinematic  | Typography, lyric colors, context opacity, layout, background, motion/glow, ambient effects and track details                       |
| Lyrics     | Offset, LRCLIB lookup, automatic `.lrc` cache and clear downloaded lyrics                                                           |

The expanded panel targets **860 × 720 logical pixels**, clamped to the current
monitor's available work area with a 32px size allowance. This also accommodates
portrait displays and Windows scaling. Tabs scroll internally; the footer remains
visible. API selection and lyric font size do not enlarge Settings. Closing it
restores the compact overlay position and selected presentation.

The settings tabs inherit Classic's background color, transparency, text colors,
and corner radius. The live lyric header remains above the tabs while playback
continues. Opening and closing Settings expands/collapses the existing card with
a 220ms eased animation. Classic lyric changes use a shared upward block transition:
the next lyric moves into the active slot while the outgoing lyric fades upward.
Transitions last up to 360ms, shortened for closely timed lyrics; seeking and
track changes reset directly to the correct line.

- **Apply** validates, writes `.env`, and applies changes while keeping Settings open.
- **Save** applies changes and closes Settings.
- **Cancel**, **Close**, and **Shift+S** discard edits since the last Apply/Save and restore previews.
- Playback source, credentials, or polling changes reconnect automatically after Apply/Save.
- **Reload Playback** / **Ctrl+R** reconnects the applied configuration; apply pending edits first.
- **Reset this tab to defaults** edits only that tab and requires Apply/Save. Playback reset preserves credentials.
- Clearing downloaded lyrics is immediate, confirmed separately, and cannot be undone with Cancel.
- Startup and presentation changes from the tray update the corresponding fields without discarding other pending edits.

### Display Presets

- `Card Default` keeps the original rounded lyric card with one active lyric line.
- `Floating Minimal` hides the card and track information so only the active lyric remains. A subtle background and the overlay buttons appear on hover.
- `Floating Context` adds the next lyric below the active lyric in a smaller, dimmer style.
- `Track Info Gap` controls the space before the title and artist. It updates the overlay preview immediately and remains adaptive when lyrics wrap to two lines.
- Floating presets always show Settings and Hide controls on hover. `Card Controls on Hover` only changes the behavior of `Card Default`.
- Changing the detailed display controls to a combination that does not match a built-in preset is shown as `Custom`.
- Opening Settings always restores the full card temporarily so the controls remain readable.

### Album Cover

- Album artwork is optional and disabled by default.
- Enable `Show album cover` in Settings to place a 48px rounded cover beside the lyrics.
- Spotify API mode uses the album image URL from Spotify; Non-API mode uses artwork exposed by the Windows media session when available.
- If artwork is loading, missing, or invalid, Lyricfy automatically keeps the normal lyric-only layout without a placeholder or error.
- Floating presets can keep artwork `Always Visible` or show it only `On Hover`.
- Artwork and the lyric block remain vertically centered with each other in every display mode, including wrapped lyrics and `Current + Next`.
- Artwork keeps its compact rounded corners and disappears without leaving a gap when unavailable.

### Overlay Corner Radius

- `Overlay Corner Radius` controls the rounded corners of the Card background, expanded Settings, and subtle Floating hover background.
- The supported range is `0` to `40` pixels. `0` produces square corners and the default remains `30` pixels.
- Album artwork keeps its own fixed 8px corner radius.

`Floating Cover` and `Overlay Corner Radius` are under **Appearance → Artwork & layout**.

`PLAYBACK_SOURCE` supports:

- `windows` for local Windows media session playback detection
- `spotify_api` to force the previous Spotify Web API flow

The compact tray menu contains:

- `Show Overlay`
- `Hide Overlay`
- `Reset Position` -> return the overlay to top-center on its current monitor
- `Presentation` -> `Classic` or `Cinematic`
- `Startup` -> enable Windows auto start and choose whether Lyricfy opens visible or starts hidden in the tray
- `Settings…`
- `Lyricfy v<version>` (informational)
- `Exit Lyricfy`

Select **Settings → Playback** to switch Non-API / API. Display presets and
overlay controls are in Settings; the version is under General → About.

Recommended value:

```env
POLL_INTERVAL_MS=1000
```

This keeps Spotify playback detection responsive without polling too aggressively.

## Lyric Offset

`Lyric Offset (ms)` shifts the displayed lyric timing:

- Positive values show lyrics earlier
- Negative values show lyrics later

Examples:

- `250` shows lyrics 250 ms earlier
- `-300` shows lyrics 300 ms later

## Local LRC Files

Place local lyric files in `assets/lrc/` with this naming format:

```text
Artist - Title.lrc
```

Example:

```text
Coldplay - Yellow.lrc
```

Example content:

```text
[00:10.00]Look at the stars
[00:13.50]Look how they shine for you
[00:18.20]And everything you do
```

Lyricfy sanitizes invalid Windows filename characters when matching local files. UTF-8 is recommended; UTF-16 and the Windows system encoding are also supported.

Lyrics fetched from LRCLIB can be cached automatically as `.lrc` files in `assets/lrc/downloaded/`. This cache is reused on the next app launch and can be cleared from the settings panel.

If you want to disable this behavior, set `AUTO_SAVE_FETCHED_LRC=false` in `.env` or uncheck it in the settings panel and save.

If an LRCLIB exact lookup fails because of a network timeout or request error, Lyricfy can retry using a narrower search fallback before giving up.

## Build

Build the standalone executable with:

```powershell
build.bat
```

Output:

```text
dist\Lyricfy.exe
```

The build script packages the app as a one-file windowed executable and includes the application icon.

## Runtime Behavior

- The overlay opens near the top-center of the screen
- The overlay can appear first and continue connecting to Spotify in the background during startup
- Closing the overlay hides it to the system tray instead of exiting
- Hiding the overlay, or starting hidden, pauses Spotify polling until the overlay is shown
- Opening Lyricfy while it is already running shows the running overlay instead of starting a second one
- The tray icon remains available for reopening settings or exiting the app
- The app starts in `Non-API` mode by default unless you explicitly saved `API` mode in `.env`
- If lyrics are available, the main line shows the current lyric and the second line shows `Title - Artist` briefly at the start of the song
- If lyrics are not available yet, the main line shows the track title and the second line shows the artist
- While lyric lookup is still running or retrying, the overlay shows `Fetching lyrics...`
- If lyric lookup still fails after automatic retries, the overlay briefly shows `No lyric found` and then returns to the title and artist view
- If playback is paused, the overlay shows a paused status
- If Windows media session access is unavailable, the overlay prompts you to open Spotify desktop and retry

## Keyboard Shortcuts

- `Shift+C` toggles between the lyric color and the custom toggle lyric color
- `Shift+S` opens or closes the settings panel
- `Shift+F` hides the overlay to the system tray
- `Ctrl+R` reloads the Spotify connection without opening settings
- `Shift+H` snaps the overlay to its top-center home position on the current monitor
- Compact mode may be positioned partly off-screen; Settings stays fully visible and `Shift+H` restores the overlay if needed

## Notes

- Lyric sync is based on Spotify `progress_ms`
- External synced lyrics may not exactly match the track version currently playing
- Local `.lrc` files are the most reliable option when exact timing matters
- Spotify polling defaults to 1 second for faster track change detection
- Spotify API rate limiting is handled with a temporary cooldown message in the overlay, using the wait time Spotify requests

## Sources

- Windows Global System Media Transport Controls session for playback state
- LRCLIB for synced lyric fallback

## Author

Created by Stephanus Kevin Andika Rata
Contact: kevinandika18@gmail.com
