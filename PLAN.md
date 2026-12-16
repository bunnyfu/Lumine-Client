# Lumine-Client macOS + World of Warcraft — durable plan

Status: in progress (started 2026-12-15)
Fork: `bunnyfu/Lumine-Client` (upstream `LumineResearch/Lumine2`), cloned at
`~/Developer/Radeon/Lumine-Client`.
Target server: the Radeon-based Lumine inference server, separate lane at
`~/Developer/Radeon/Lumine`, reached through the stock Lumine2 HTTP API
(`/health`, `/v1/chat/completions`, `/reset`) via `MODEL_API_URL` /
`--model-api-url`. The Mac never runs the server.

## Goal

Fork the Lumine 2 **game client** (`client/`) to run natively on macOS and
control a native macOS **World of Warcraft** window: screen capture at 5 Hz,
keyboard/mouse input at 30 Hz, focus tracking, safety stops, and prompt/config
for WoW. Everything platform-neutral (model client, action protocol, run loop,
continuity, logging, config) stays untouched.

## Hard constraints / decisions

- macOS 27.2.1 arm64 (M3 Max), Python 3.11.9 venv at `client/.venv`.
- Main display 3440x1440 (primary), second display 1440x2560 rotated.
- WoW install (verified 2026-12-15): the active, updated client is **Classic
  Era** (`wowf`, version 1.60.1.71427) in
  `_forever_/World of Warcraft.app/Contents/MacOS/World of Warcraft` (120 MB,
  running with `-launcherlogin -uid wowf`). Retail `_retail_` is a stale 204 MB
  remnant with no MacOS binary; `Data/wowf` + `Data/data` hold the Classic Era
  data. Process name reported by ps/psutil is `World of Warcraft` (ps comm is
  truncated to `World of Warcra`). WoW creates 30px-tall layer-0 helper windows
  plus a layer-3 64px window; `find_game_windows`/`foreground_window` filter
  normal windows to >= 64x64 and prefer on-screen windows.
- Input = Quartz `CGEventPost` at the HID tap (requires Accessibility TCC).
  Relative mouse = absolute posted mouse/drag events with
  `kCGMouseEventDeltaX/Y` set; games reading raw HID or pointer-locked mouse
  look are the main fidelity risk (validate with WoW right-click mouselook).
- Capture = ScreenCaptureKit via PyObjC (`pyobjc-framework-ScreenCaptureKit`),
  monitor capture + crop to focused window using `CGWindowListCopyWindowInfo`
  bounds, scaled from points to capture pixels. Requires Screen Recording TCC.
- Stop hotkey = poll `CGEventSourceKeyState` for Ctrl (L/R) + F12 (no
  Input Monitoring event tap needed). Ctrl+C always works.
- `CAPTURE_BEFORE_COUNTDOWN = True` so permission failures/consent happen
  before the countdown, like Linux.
- No new package name fork churn; stay `lumine2-client` so upstream merges
  are clean. New files are additive: `env/macos_*.py`, `tests/test_macos.py`,
  `client/docs/MACOS.md`, `client/install_macos.sh`, prompt/config entries.
- Secrets/credentials/permissions are user-granted in System Settings; the
  client prints precise instructions and exits cleanly when missing.

## Backend contract (what `game_env.py`/`stop_hotkey.py` require)

`env/macos_desktop.py` exports:
- `CAPTURE_BEFORE_COUNTDOWN = True`
- `open_input()`, `close_input()`, `close_display()`
- `start_capture(monitor_index, *, store_frame, capture_failed, capture_closed,
  stop_event)` -> control with `.stop()`; must deliver raw frames to
  `store_frame(frame, captured_monotonic=...)`; BGRA or BGR ndarray uint8.
- `foreground_window() -> window_id|None`
- `foreground_game_window() -> (window_id, pid)` (adopt foreground; may be
  `(None, None)` with app identity)
- `window_exists(window_id)`, `window_title(window_id)`,
  `activate_window(window_id) -> error|None`
- `find_game_windows(process_name) -> [(pid, window_id)]`
- `capslock_on() -> bool`
- `stop_chord_reader() -> (pressed_fn, close_fn)`
- optional hooks probed with `getattr`: `center_pointer(window)`,
  `confine_pointer(window)`, `pointer_confinement(window)` context manager,
  `crop_frame_to_window(frame, window)` (new generic hook used by
  `game_env._crop_frame_to_window`).

`env/macos_input.py` exports (names match Linux/Windows):
- `KEYBOARD_MAPPING` (keys = same set as `windows_input.KEYBOARD_MAPPING`,
  values = macOS virtual key codes)
- `MOUSE_BUTTONS = {"left", "middle", "right"}`
- `set_key(key, pressed)`, `set_mouse_button(button, pressed)`,
  `move_mouse(dx, dy)`, `scroll(clicks)` -> truthy on success, False on
  rejected unknown key / failure.

`env/__init__.py`: add `sys.platform == "darwin"` branch returning
`(macos_desktop, macos_input)`; error message mentions Windows, Linux, macOS.

Shared edits allowed:
- `game_env.py`: dispatch window crop through optional `desktop.crop_frame_to_window`
  hook, keep Windows code unchanged; mac crop gate.
- `cli.py`: enable `crop_to_window` on darwin; update `--window-id` help.
- `pyproject.toml`: darwin-only PyObjC deps; mac classifier.
- `config.json`: `wow_en` entry with `process_name`.
- `prompts/games/wow_en.txt`: WoW controls/mechanics prompt (English mode
  endings from `modes/*.en.txt` will be appended).
- `mouse_guard.py`: add macOS branch (CGEventSource HID idle / synthetic-event
  filtering) or keep documented no-op until validated.

## Milestones

M0 — Fork/clone/plan (done)
- [x] GitHub fork `bunnyfu/Lumine-Client`, clone, add `upstream`.
- [x] `PLAN.md` committed to fork.

M1 — macOS input backend (done, unit + live verified)
- [x] `macos_input.py`: full keycode table matching Windows key names, modifier
  flags tracking, CGEvent keyboard/mouse/scroll posting, relative move with
  deltas + tracked position/clamping, permission preflight.
- [x] Unit tests for key table symmetry with Windows, event construction via
  injected fake Quartz layer (no TCC needed).
- Live proof: own AppKit KeyView received a/0 and shift+b/11 with shift flag;
  move_mouse(10,10) moved pointer exactly and restored.

M2 — macOS desktop: windows, focus, capture, crop (done, live verified)
- [x] Window enumeration via CGWindowList (id, pid, layer, bounds, title),
  foreground window, find by process (psutil + CGWindow pid), activate via
  NSRunningApplication, exists/title, Caps Lock, pointer center/confine.
  Small helper windows (<64px) filtered; works for WoW Classic Era (pid 53120,
  window 2233).
- [x] Capture via `SCScreenshotManager` polled at 10 Hz (BGRA CGImage, ~25 ms
  per grab; simpler than SCStream delegate/runloop), first-frame wait, error
  path, stop, geometry for crop.
- [x] `crop_frame_to_window` hook in game_env + darwin bounds/scale mapping.
- [x] Live smoke: 5 frames in 0.5 s, 3440x1440 BGRA, crop to Terminal 3388x1395
  and WoW window bounds 1720x748; `_active_geometry` cleared on stop.
  Note: monitor capture includes whatever window is in front; client focuses
  the game before observations, so overlap only matters during setup.

M3 — safety + integration (done)
- [x] `stop_chord_reader` via CGEventSourceKeyState Ctrl+F12; `capslock_on`.
- [x] `env/__init__.py` darwin branch.
- [x] `mouse_guard` macOS: `--user-mouse-pause-ms` currently no-op on macOS;
  documented in docs/MACOS.md (optional future work).
- [x] `client/install_macos.sh` (uv venv, editable install, TCC checks and
  exact System Settings instructions), `client/docs/MACOS.md`, README links.

M4 — World of Warcraft support (prompt tuned to actual bindings)
- [x] `prompts/games/wow_en.txt` + config `wow_en` (`process_name`); Classic
  Era wording.
- [x] Confirmed game process/window discovery on running WoW (Classic Era
  `_forever_`; retail not installed).
- [x] Read `_forever_/WTF/Account/SLAVIAN17/bindings-cache.wtf` and updated the
  prompt: Q/E/R/F/V/C/X/Z/` are abilities (not strafe/interact/menus); I is
  character panel; T is Reply; MB is autorun; One-Four are action bar slots,
  Five-Zero unbound; Shift variants listed. Loot/talk remains RB.

M5 — Verification
- [x] `python -m unittest discover -s tests`: 180 tests OK on macOS (86
  platform skips); `tests/test_macos.py` covers key table, input, desktop,
  geometry, capture loop, crop hook.
- [x] Live capture frame of WoW content with game focused: cropped 1720x748
  BGRA frames of Classic Era in Stormwind auction house, observation age
  15-101 ms; visual diffs for movement, mouselook and keys.
- [x] Live input smoke in WoW (2026-12-15): W/S movement, RB mouselook + and -,
  Space jump, scroll +6/-6, LMB click (selected nearby player), key 1 (WoW
  showed "You cannot attack that target."), focus loss/release/restore via
  Terminal activation (paused, released W, restored WoW, re-pressed W,
  released cleanly), `close()` released all keys/buttons. WoW window is
  currently windowed 1720x748 at (771,39) on the primary display.
- [ ] Live Ctrl+F12 physical stop test (requires pressing the key during a
  run; reader uses CGEventSourceKeyState).
- [ ] End-to-end against Radeon Lumine server when that lane is ready
  (`MODEL_API_URL`, `/health`, one action round, `--max-steps 1`).

## Action timing tuning (2026-12-16)

Symptom: first server run logged `action_slices_duration_ms` 1.18-1.59 s for a
200 ms six-slice batch. Profiling on the WoW desktop found four compounding
costs, all in the macOS client path:

1. `window_exists` / `window_title` / `window_bounds` used
   CGWindowListCopyWindowInfo(OptionAll) over every window (~200 entries,
   11-15 ms each, 2-50 ms under WindowServer load). Focus and pointer
   confinement call these several times per 33 ms slice.
2. `foreground_window()` built Python dicts for every on-screen window and
   converted every bounds dictionary; measured p50 4.8 ms / p90 12.5 ms.
3. `_execute_one_step` started its slice clock after focus/confine checks, so
   per-slice overhead sat outside the slice budget, and each slice waited its
   own full duration, so wakeup oversleep accumulated over the batch.
4. macOS `threading.Event.wait` / `time.sleep` / `mach_wait_until` oversleep
   by ~3 ms; six independent waits add ~18-20 ms.

Fixes:
- `_window_record` uses CGWindowListOptionIncludingWindow for one window
  (~0.16-0.45 ms, p99 ~5 ms under load).
- `foreground_window()` reads the on-screen NSDictionary entries directly
  (layer, alpha, bounds, number; no dict copies); ~0.29 ms p50.
- `window_focus_state(window)` returns focused/unfocused/missing; focused path
  uses the real foreground window id from CGWindowList and no single-window
  query. NSWorkspace.frontmostApplication() was tried and rejected: it kept
  reporting an old app after Terminal was activated via activate_window.
- `game_env` uses a fast optional desktop `window_focus_state` hook (Windows/
  Linux fallback unchanged) and schedules slice deadlines on the batch clock
  via `_slice_schedule` attributes (keeps `_execute_one_step(action)` signature
  for existing fakes/tests). Per-slice work and an overshooting wait are
  absorbed by the next slice instead of extending the batch.
- macOS `ActionTimer.wait` sleeps to 5 ms before the deadline and spins the
  remainder, cutting wait(30 ms) from ~33.5 ms to 30.04 ms avg and keeping stop
  event polling responsive.

Verification after final edits:
- `python -m unittest discover -s tests`: 185 tests OK (86 platform skips),
  including the Windows timing stub simulation (200 ms / 0 overrun).
- Live WoW (1920x1080 @2x Retina, display switched during session):
  capture crop 3738x1622 BGRA (scale 2.0 mapping verified), observation age
  9-20 ms.
- Live real `GeneralGameEnv.step` through the full focus/capture path:
  `action_slices_duration_ms` 200.02-200.55 ms noop (avg 200.11 ms), Shift
  batch 200.06 ms (was 1.18-1.59 s).
- Live focus loss: Terminal activation detected unfocused in 24 ms, held key
  released, pause printed, WoW restore reactivated and re-pressed, then
  released cleanly; `close()` leaves no held keys/buttons.
- ActionTimer.wait(30 ms): avg 30.04 ms, min 30.01, max 30.39 ms.

## Verification commands

- Unit tests: `cd client && .venv/bin/python -m unittest discover -s tests -v`
- macOS-only tests: `.venv/bin/python -m unittest tests.test_macos -v`
- Smoke: `.venv/bin/python scripts/macos_smoke.py` (temporary, delete after)
- Live: `.venv/bin/python run.py --game wow_en --process-name "World of Warcraft" --max-steps 1 ...`

## Open questions / risks

- ScreenCaptureKit PyObjC method names and async completion handling — verify
  against installed framework before writing.
- TCC permission state for the terminal/venv process; permission grant may
  require restarting the process.
- WoW may ignore synthetic relative mouse deltas under pointer capture; if so
  test `CGAssociateMouseAndMouseCursorPosition(False)` mode or alternative
  (event tap injection / IOHID user device) before changing the approach.
- WoW on macOS Retina/scaling: capture is physical pixels; window bounds are
  points — crop must use the recorded scale factor and display bounds.
- Radeon Lumine server must match the client's expected `/health` schema and
  chat-completions action protocol; track in server lane.
