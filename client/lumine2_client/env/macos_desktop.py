"""macOS desktop backend: capture, window focus, pointer and key state.

Windows come from CGWindowListCopyWindowInfo, activation through
NSRunningApplication, and capture from ScreenCaptureKit (macos_capture).
"""

from contextlib import nullcontext
import os

from lumine2_client.env import macos_capture, macos_input

CAPTURE_BEFORE_COUNTDOWN = True
F12_KEYCODE = 0x6F
CTRL_KEYCODES = (0x3B, 0x3E)
CAPS_LOCK_FLAG = 0x00010000

QUARTZ = None
APPKIT = None


def _quartz():
    global QUARTZ
    if QUARTZ is None:
        import Quartz
        QUARTZ = Quartz
    return QUARTZ


def _appkit():
    global APPKIT
    if APPKIT is None:
        import AppKit
        APPKIT = AppKit
    return APPKIT


def open_input():
    macos_input.open_device()


def close_input():
    macos_input.close_device()


def close_display():
    """Quartz window calls hold no connection."""


def start_capture(monitor_index, *, store_frame, capture_failed, capture_closed, stop_event):
    return macos_capture.start_capture(
        monitor_index, store_frame=store_frame, capture_failed=capture_failed,
        capture_closed=capture_closed, stop_event=stop_event)


def _window_infos(on_screen_only=True):
    q = _quartz()
    options = q.kCGWindowListOptionOnScreenOnly if on_screen_only else q.kCGWindowListOptionAll
    options |= q.kCGWindowListExcludeDesktopElements
    infos = q.CGWindowListCopyWindowInfo(options, q.kCGNullWindowID) or ()
    return [dict(info) for info in infos]


def _bounds_tuple(info, q):
    bounds = info.get(q.kCGWindowBounds)
    if bounds is None:
        return None
    try:
        values = dict(bounds)
        return (float(values["X"]), float(values["Y"]),
                float(values["Width"]), float(values["Height"]))
    except (KeyError, TypeError, ValueError):
        try:
            return (float(bounds.origin.x), float(bounds.origin.y),
                    float(bounds.size.width), float(bounds.size.height))
        except Exception:
            return None


def _window_record(window, on_screen_only=False):
    """Return one window's info with a single-window query.

    Window-list queries scan every window on the system (100-250 entries, ~11
    ms here); the IncludingWindow option returns just the requested window in
    ~0.15 ms, which matters because focus and pointer checks run per slice.
    """
    q = _quartz()
    try:
        wanted = int(window)
    except (TypeError, ValueError):
        return None
    options = q.kCGWindowListOptionIncludingWindow
    infos = q.CGWindowListCopyWindowInfo(options, wanted) or ()
    for info in infos:
        info = dict(info)
        try:
            if int(info.get(q.kCGWindowNumber, -1)) == wanted:
                return info
        except (TypeError, ValueError):
            continue
    return None


def _owner_pid(info, q):
    try:
        return int(info.get(q.kCGWindowOwnerPID))
    except (TypeError, ValueError):
        return None


MIN_WINDOW_SIZE = 64  # games such as WoW create 30px helper windows on layer 0


def _normal_window(info, q):
    """Return (number, pid, bounds) for a real application window, else None."""
    try:
        layer = int(info.get(q.kCGWindowLayer, 0))
        alpha = float(info.get(q.kCGWindowAlpha, 1.0))
        number = int(info.get(q.kCGWindowNumber))
    except (TypeError, ValueError):
        return None
    if layer != 0 or alpha <= 0:
        return None
    bounds = _bounds_tuple(info, q)
    if bounds is None or bounds[2] < MIN_WINDOW_SIZE or bounds[3] < MIN_WINDOW_SIZE:
        return None
    return number, _owner_pid(info, q), bounds


def foreground_window():
    """Window number of the frontmost normal application window."""
    q = _quartz()
    infos = q.CGWindowListCopyWindowInfo(
        q.kCGWindowListOptionOnScreenOnly | q.kCGWindowListExcludeDesktopElements,
        q.kCGNullWindowID) or ()
    for info in infos:
        try:
            if int(info.get(q.kCGWindowLayer, 0)) != 0:
                continue
            if float(info.get(q.kCGWindowAlpha, 1.0)) <= 0:
                continue
            bounds = info.get(q.kCGWindowBounds)
            if bounds is None:
                continue
            if (float(bounds["Width"]) < MIN_WINDOW_SIZE
                    or float(bounds["Height"]) < MIN_WINDOW_SIZE):
                continue
            return int(info.get(q.kCGWindowNumber))
        except (TypeError, ValueError, KeyError):
            continue
    return None


def foreground_game_window():
    """Adopt the focused window as the game; return (window, pid)."""
    number = foreground_window()
    if number is None:
        return None, None
    info = _window_record(number, on_screen_only=False)
    return number, (_owner_pid(info, _quartz()) if info is not None else None)


def window_focus_state(window):
    """Return 'focused', 'unfocused' or 'missing' from the real foreground window.

    Comparing window ids matches game_env's focus contract. A focused check
    needs only the on-screen window list; the slower single-window query runs
    only when the game is not the foreground window (to tell a hidden window
    from a closed one). NSWorkspace.frontmostApplication() was tried here and
    rejected: in this session it kept reporting an old frontmost application
    after Terminal was activated, while CGWindowList correctly showed Terminal.
    """
    try:
        key = int(window)
    except (TypeError, ValueError):
        return "missing"
    if foreground_window() == key:
        return "focused"
    return "unfocused" if _window_record(key, on_screen_only=False) is not None else "missing"


def window_exists(window):
    return _window_record(window, on_screen_only=False) is not None


def window_title(window):
    q = _quartz()
    info = _window_record(window, on_screen_only=False)
    if info is None:
        return ""
    title = info.get(q.kCGWindowName) or info.get(q.kCGWindowOwnerName) or ""
    return str(title)


def window_bounds(window):
    q = _quartz()
    info = _window_record(window, on_screen_only=False)
    return _bounds_tuple(info, q) if info is not None else None


def activate_window(window):
    """Activate the process owning this window; return an error if macOS refuses."""
    q = _quartz()
    info = _window_record(window, on_screen_only=False)
    if info is None:
        return RuntimeError(f"Window {window} does not exist")
    pid = _owner_pid(info, q)
    if pid is None:
        return RuntimeError(f"Window {window} has no owning process")
    appkit = _appkit()
    app = appkit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is None:
        return RuntimeError(f"Process {pid} is no longer running")
    try:
        if app.isHidden():
            app.unhide()
        options = appkit.NSApplicationActivateAllWindows | appkit.NSApplicationActivateIgnoringOtherApps
        activated = app.activateWithOptions_(options)
    except Exception as exc:
        return exc
    if not activated:
        return RuntimeError(f"macOS refused to activate process {pid}")
    return None


def _normalized_name(name):
    return "".join(ch for ch in (name or "").casefold().strip() if ch.isalnum())


def _process_matches(name, cmdline, wanted):
    name = (name or "").casefold()
    wanted = (wanted or "").casefold()
    if not wanted:
        return False
    if name == wanted:
        return True
    # macOS p_comm is cut to 15 characters (MAXCOMLEN 16 with terminator).
    if len(name) == 15 and wanted.startswith(name):
        return True
    if cmdline:
        executable = str(cmdline[0]).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        if executable.casefold() == wanted:
            return True
    return False


def find_game_windows(process_name):
    """Return (pid, window) for visible normal windows of matching processes."""
    import psutil

    q = _quartz()
    wanted = process_name.casefold().strip()
    pids = set()
    for process in psutil.process_iter(["name", "cmdline", "exe"]):
        try:
            info = process.info
            if (_process_matches(info.get("name"), info.get("cmdline"), wanted)
                    or _normalized_name(os.path.basename(info.get("exe") or "")) == _normalized_name(wanted)):
                pids.add(process.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    windows = []
    if pids:
        # Prefer windows on the current Space; fall back to hidden/minimized or
        # other-Space windows (which can still be activated) when none are shown.
        for on_screen_only in (True, False):
            candidates = []
            for window_info in _window_infos(on_screen_only):
                normal = _normal_window(window_info, q)
                if normal is None or normal[1] not in pids:
                    continue
                number, pid, bounds = normal
                candidates.append((-(bounds[2] * bounds[3]), pid, number))
            if candidates:
                candidates.sort()
                windows = [(pid, number) for _, pid, number in candidates]
                break
    if not windows:
        print(f"No visible window for running process {process_name!r}. Open the game or "
              "check --process-name / config.json (the launcher is a different process).",
              flush=True)
    return windows


def window_geometry(window):
    return window_bounds(window)


def center_pointer(window):
    """Place the pointer in the window center before the first action."""
    return confine_pointer(window, center=True)


def confine_pointer(window, *, center=False):
    """Keep the pointer inside the game window to avoid other displays."""
    if os.environ.get("POINTER_CONFINE") == "0":
        return False
    bounds = window_bounds(window)
    if bounds is None:
        return False
    x, y, width, height = bounds
    if width <= 0 or height <= 0:
        return False
    margin = min(8, max(1, min(width, height) // 4))
    left, right = x + margin, x + width - margin - 1
    top, bottom = y + margin, y + height - margin - 1
    pointer_x, pointer_y = macos_input.pointer_location()
    if center:
        return macos_input.warp_pointer((left + right) / 2, (top + bottom) / 2)
    if left <= pointer_x <= right and top <= pointer_y <= bottom:
        return False
    return macos_input.warp_pointer(min(max(pointer_x, left), right),
                                    min(max(pointer_y, top), bottom))


def pointer_confinement(window):
    """macOS has no ClipCursor equivalent; per-move confinement covers it."""
    return nullcontext()


def crop_frame_to_window(frame, window):
    """Crop a monitor capture to the game window's bounds in capture pixels."""
    geometry = macos_capture.active_geometry()
    if geometry is None or not window:
        return frame
    bounds = window_bounds(window)
    if bounds is None:
        return frame
    rect = macos_capture.crop_rect(
        bounds, geometry["display_rect"], geometry["scale_x"], geometry["scale_y"], frame.shape)
    if rect is None:
        return frame
    x1, y1, x2, y2 = rect
    frame_height, frame_width = frame.shape[:2]
    if x1 == 0 and y1 == 0 and x2 == frame_width and y2 == frame_height:
        return frame
    return frame[y1:y2, x1:x2].copy()


def capslock_on():
    q = _quartz()
    flags = q.CGEventSourceFlagsState(q.kCGEventSourceStateHIDSystemState)
    return bool(flags & CAPS_LOCK_FLAG)


def stop_chord_reader():
    """Return (pressed, close) for Ctrl+F12 via the HID key state."""
    q = _quartz()

    def pressed():
        state = q.kCGEventSourceStateHIDSystemState
        return bool(q.CGEventSourceKeyState(state, F12_KEYCODE)
                    and any(q.CGEventSourceKeyState(state, code) for code in CTRL_KEYCODES))

    return pressed, lambda: None
