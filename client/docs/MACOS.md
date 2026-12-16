# macOS (experimental)

The game client runs natively on macOS with the same model server API as Windows and Linux. It captures the screen through ScreenCaptureKit and injects keyboard/mouse input through Quartz HID events. The model server still runs on Linux/NVIDIA (or the Radeon Lumine server lane); the Mac only runs the client.

## Requirements

- macOS 14+ (ScreenCaptureKit and `SCScreenshotManager`), Apple Silicon or Intel
- Python 3.10+ (the installer uses 3.11 through `uv`)
- A native macOS game window, or a game under a compatibility layer that exposes a normal window
- **Screen Recording** and **Accessibility** permissions for the app running the client (Terminal, iTerm, or your launcher). Both are in System Settings -> Privacy & Security. Grant them, then restart the terminal/client; changes do not always apply to an already-running process.
- Pointer acceleration: for the most predictable mouse movement, set System Settings -> Mouse -> Pointer acceleration to off (Linux uses the flat profile equivalently).

## Install

From `client/`:

```bash
bash install_macos.sh
```

The installer creates `.venv`, installs the client with the macOS PyObjC dependencies (`pyobjc-framework-Cocoa`, `-Quartz`, `-ScreenCaptureKit`, `-ApplicationServices`), checks the entry point, and reports missing permissions with the exact System Settings path.

Manual install:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m lumine2_client --help
```

## Run

Open the game first and leave it in a playable scene. Point the client at the server (for the Radeon server, use its reachable address; `localhost` works only when the server runs on the Mac, which is not supported):

```bash
export MODEL_API_URL="http://<server-address>:8000/v1/chat/completions"
./.venv/bin/python run.py \
  --game wow_en \
  --process-name "World of Warcraft" \
  --instruction "Progress through the main storyline" \
  --start-delay 5 \
  --max-steps 0 \
  --execution-data-path "execution_data/wow_run1.jsonl"
```

- `--monitor-index 1` is the main display (the screen with the menu bar). The client captures that monitor and crops to the focused game window unless `--no-crop-window` is passed.
- `--window-id` accepts a CGWindowID in decimal or `0x` hex instead of a process name.
- `--process-name "World of Warcraft"` matches the game binary, not the Battle.net or WoW launcher. If your install's executable has another name, check `ps -axo pid,comm | grep -i warcraft` and use that basename (macOS truncates `comm` to 15 characters; the client also matches the full command-line basename).
- Stop with **Ctrl+F12** (global, read from HID key state) or **Ctrl+C** in the terminal. Stopping releases all keys and mouse buttons.

## World of Warcraft notes

- Recommended display mode: windowed fullscreen (borderless) at the display's native resolution, 100% display scaling. The capture is cropped to the game window, so the client terminal should not overlap it on the captured monitor during a run (or use `--no-crop-window` and keep other windows off the monitor).
- The bundled prompt `prompts/games/wow_en.txt` and the `wow_en` entry in `config.json` are tuned to the Classic Era bindings in `_forever_/WTF/Account/SLAVIAN17/bindings-cache.wtf`: WASD movement, Space jump, right mouse button + mouse to turn the camera, Tab nearest enemy, action bar on 1-4, and abilities rebound to Q/E/R/F/V/C/X/Z/` plus Shift variants; loot/talk is right-click and I opens the character panel. If your bindings change, update the prompt to match.
- Mouse look (holding the right mouse button and moving the mouse) is sent as relative deltas on Quartz mouse/drag events. If the game ignores synthetic movement in a particular mouse-capture mode, the fallback is to adjust pointer mode or keybind camera turning (e.g. keyboard turn keys).

## Known limits

- `--user-mouse-pause-ms` is currently Windows-only (no physical-user mouse guard on macOS yet); the option is accepted and does nothing on macOS.
- There is no `ClipCursor` equivalent; pointer confinement warps the cursor back inside the game window before/after model moves, which is sufficient when the game window covers its monitor.
- macOS has no Apps/PrintScreen/ScrollLock/Pause keys; those protocol names map to Contextual Menu/F13/F14/F15.
- Screen capture reads BGRA frames and crops in Python; at 10 Hz on a 3440x1440 or Retina 2x display this is fine on Apple Silicon. Window crop geometry converts point bounds to capture pixels using the display backing scale (verified at 1x and 2x).
- macOS timer wakeups oversleep by ~3 ms; the real-time action timer sleeps to 5 ms before each slice deadline and spins the remainder so six-slice batches land at ~200 ms instead of drifting to ~220 ms. macOS focus checks use a single-window `CGWindowListOptionIncludingWindow` query plus the on-screen window list instead of scanning every window; `NSWorkspace.frontmostApplication()` is not used for focus because it can stay stale after programmatic activation.
