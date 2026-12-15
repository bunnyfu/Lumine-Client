"""macOS screen capture: ScreenCaptureKit screenshots polled into BGRA frames.

ScreenCaptureKit is fetched through PyObjC. Frames are taken with
SCScreenshotManager at CAPTURE_FPS; a full 3440x1440 capture takes ~25 ms on an
M3 Max, comfortably faster than the model's 5 Hz sampling and 200 ms budget.
Screen Recording permission is required for the process running the client.
"""

import threading
import time

import numpy as np

CAPTURE_FPS = 10  # upper bound; the model samples at 5 Hz and wants the newest frame
FIRST_FRAME_SECONDS = 10
STOP_SECONDS = 2
GRAB_TIMEOUT_SECONDS = 5
CONTENT_TIMEOUT_SECONDS = 10
PIXEL_FORMAT_BGRA = 0x42475241  # kCVPixelFormatType_32BGRA
SETUP_HELP = (
    "Grant Screen Recording permission to the application running the client: System Settings -> "
    "Privacy & Security -> Screen & System Audio Recording (Screen Recording on older macOS), "
    "enable Terminal/iTerm/the Python launcher, then restart it.")

SCREEN_CAPTURE = None
QUARTZ = None
APPKIT = None


def _sck():
    global SCREEN_CAPTURE
    if SCREEN_CAPTURE is None:
        import ScreenCaptureKit
        SCREEN_CAPTURE = ScreenCaptureKit
    return SCREEN_CAPTURE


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


def _error_text(error):
    try:
        return str(error.localizedDescription())
    except Exception:
        return str(error)


def _shareable_content():
    sck = _sck()
    done = threading.Event()
    result = {}

    def handler(content, error):
        result["content"] = content
        result["error"] = error
        done.set()

    sck.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
        True, True, handler)
    if not done.wait(CONTENT_TIMEOUT_SECONDS):
        raise RuntimeError(f"ScreenCaptureKit did not respond. {SETUP_HELP}")
    if result.get("error") is not None:
        raise RuntimeError(
            f"Screen capture is unavailable: {_error_text(result['error'])}. {SETUP_HELP}")
    content = result.get("content")
    if content is None:
        raise RuntimeError(f"Screen capture returned no displays. {SETUP_HELP}")
    return content


def screens():
    """Displays in NSScreen order (main display first) with Quartz geometry.

    Returns dicts with display_id, display_rect (x, y, width, height in points),
    and backing scale.
    """
    q = _quartz()
    appkit = _appkit()
    displays = []
    for screen in appkit.NSScreen.screens():
        number = screen.deviceDescription().get("NSScreenNumber")
        if number is None:
            continue
        display_id = int(number)
        rect = q.CGDisplayBounds(display_id)
        displays.append({
            "display_id": display_id,
            "display_rect": (float(rect.origin.x), float(rect.origin.y),
                             float(rect.size.width), float(rect.size.height)),
            "scale": float(screen.backingScaleFactor()),
        })
    return displays


def select_display(displays, display_order, monitor_index):
    """Pick the SCDisplay for a 1-based monitor index in screens() order."""
    if not 1 <= monitor_index <= len(display_order):
        raise RuntimeError(
            f"--monitor-index {monitor_index} is out of range: macOS reports "
            f"{len(display_order)} display(s)")
    wanted = int(display_order[monitor_index - 1]["display_id"])
    for display in displays:
        if int(display.displayID()) == wanted:
            return display
    raise RuntimeError(
        f"Display {wanted} is not available for capture. {SETUP_HELP}")


def _require_screen_recording():
    q = _quartz()
    if not q.CGPreflightScreenCaptureAccess():
        q.CGRequestScreenCaptureAccess()
        raise RuntimeError(f"Screen Recording permission is not granted. {SETUP_HELP}")


def _grab_image(content_filter, config):
    sck = _sck()
    done = threading.Event()
    result = {}

    def handler(image, error):
        result["image"] = image
        result["error"] = error
        done.set()

    sck.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
        content_filter, config, handler)
    if not done.wait(GRAB_TIMEOUT_SECONDS):
        raise RuntimeError("Screen capture timed out waiting for a frame")
    if result.get("error") is not None:
        raise RuntimeError(f"Screen capture failed: {_error_text(result['error'])}")
    image = result.get("image")
    if image is None:
        raise RuntimeError("Screen capture returned no image")
    return image


def _image_to_array(image, q):
    """Copy a BGRA CGImage into a numpy array, dropping row padding."""
    width = int(q.CGImageGetWidth(image))
    height = int(q.CGImageGetHeight(image))
    row_bytes = int(q.CGImageGetBytesPerRow(image))
    data = q.CGDataProviderCopyData(q.CGImageGetDataProvider(image))
    buffer = np.frombuffer(bytes(data), dtype=np.uint8)
    if width <= 0 or height <= 0 or len(buffer) < row_bytes * height:
        raise RuntimeError("Screen capture returned a malformed image")
    rows = buffer[:row_bytes * height].reshape(height, row_bytes)
    return rows[:, :width * 4].reshape(height, width, 4)


_active_geometry = None


def active_geometry():
    """Geometry of the running capture, or None."""
    return _active_geometry


def crop_rect(window_bounds, display_rect, scale_x, scale_y, frame_shape):
    """Map a window's global point bounds into capture pixels.

    Returns (x1, y1, x2, y2) clipped to the frame, or None when the window is
    too small or off this display.
    """
    if not window_bounds or not display_rect:
        return None
    wx, wy, ww, wh = window_bounds
    dx, dy, _dw, _dh = display_rect
    frame_height, frame_width = frame_shape[:2]
    x1 = int(round((wx - dx) * scale_x))
    y1 = int(round((wy - dy) * scale_y))
    x2 = int(round((wx + ww - dx) * scale_x))
    y2 = int(round((wy + wh - dy) * scale_y))
    x1 = max(0, min(frame_width, x1))
    y1 = max(0, min(frame_height, y1))
    x2 = max(0, min(frame_width, x2))
    y2 = max(0, min(frame_height, y2))
    if x2 - x1 < 64 or y2 - y1 < 64:
        return None
    return x1, y1, x2, y2


class Capture:
    """A capture thread that polls ScreenCaptureKit into store_frame."""

    def __init__(self, content_filter, config, *, display_rect, scale_x, scale_y,
                 width, height, store_frame, capture_failed, capture_closed, stop_event):
        self._filter = content_filter
        self._config = config
        self._display_rect = display_rect
        self._scale_x, self._scale_y = scale_x, scale_y
        self._width, self._height = width, height
        self._store_frame, self._capture_failed = store_frame, capture_failed
        self._capture_closed, self._stop_event = capture_closed, stop_event
        self._stop = threading.Event()
        self._thread = None
        self._first_frame = threading.Event()
        self._closed_lock = threading.Lock()
        self._closed = False
        self.failure = None

    def start(self):
        self._thread = threading.Thread(target=self._run, name="general-game-capture", daemon=True)
        try:
            self._thread.start()
        except BaseException:
            self.stop()
            raise
        deadline = time.monotonic() + FIRST_FRAME_SECONDS
        while not self._first_frame.wait(0.05):
            if self._stop_event.is_set():
                raise KeyboardInterrupt
            if self.failure is not None:
                raise RuntimeError(f"Screen capture could not start: {self.failure}. {SETUP_HELP}")
            if not self._thread.is_alive():
                if self._stop_event.is_set():
                    raise KeyboardInterrupt
                raise RuntimeError("Screen capture stopped before its first frame")
            if time.monotonic() >= deadline:
                print("Screen capture has not delivered a frame yet; still waiting.", flush=True)
                return

    def _run(self):
        q = _quartz()
        interval = 1 / CAPTURE_FPS
        stopped = False
        try:
            while not self._stop.is_set() and not self._stop_event.is_set():
                started = time.monotonic()
                image = _grab_image(self._filter, self._config)
                if self._stop.is_set() or self._stop_event.is_set():
                    stopped = True
                    break
                frame = _image_to_array(image, q)
                self._store_frame(frame, captured_monotonic=time.monotonic())
                self._first_frame.set()
                delay = started + interval - time.monotonic()
                if delay > 0 and self._stop.wait(delay):
                    stopped = True
                    break
            if self._stop.is_set() or self._stop_event.is_set():
                stopped = True
        except Exception as exc:
            if self._stop.is_set() or self._stop_event.is_set():
                stopped = True
            else:
                self.failure = exc
                self._capture_failed(exc)
        finally:
            if stopped:
                self._mark_closed()

    def _mark_closed(self):
        with self._closed_lock:
            if self._closed:
                return
            self._closed = True
        self._capture_closed()

    def stop(self):
        global _active_geometry
        self._stop.set()
        try:
            if self._thread is not None:
                self._thread.join(timeout=STOP_SECONDS)
        finally:
            self._mark_closed()
            if _active_geometry is not None and _active_geometry.get("owner") is self:
                _active_geometry = None


def start_capture(monitor_index, *, store_frame, capture_failed, capture_closed, stop_event):
    """Start capturing the chosen monitor; return a control whose stop() ends it."""
    global _active_geometry
    _require_screen_recording()
    content = _shareable_content()
    display_order = screens()
    sdisplay = select_display(content.displays(), display_order, monitor_index)
    selected = display_order[monitor_index - 1]
    points_width, points_height = selected["display_rect"][2], selected["display_rect"][3]
    display_rect = selected["display_rect"]
    scale = selected["scale"]
    width = max(1, int(round(points_width * scale)))
    height = max(1, int(round(points_height * scale)))
    scale_x = width / points_width if points_width else 1.0
    scale_y = height / points_height if points_height else 1.0

    sck = _sck()
    try:
        content_filter = sck.SCContentFilter.alloc().initWithDisplay_excludingWindows_(sdisplay, [])
    except Exception as exc:
        raise RuntimeError(f"Screen capture filter failed: {exc}. {SETUP_HELP}") from exc
    config = sck.SCStreamConfiguration.alloc().init()
    config.setWidth_(width)
    config.setHeight_(height)
    config.setPixelFormat_(PIXEL_FORMAT_BGRA)
    config.setShowsCursor_(True)
    config.setCapturesAudio_(False)

    capture = Capture(
        content_filter, config, display_rect=display_rect, scale_x=scale_x, scale_y=scale_y,
        width=width, height=height, store_frame=store_frame, capture_failed=capture_failed,
        capture_closed=capture_closed, stop_event=stop_event)
    _active_geometry = {"owner": capture, "display_rect": display_rect,
                        "scale_x": scale_x, "scale_y": scale_y}
    try:
        capture.start()
    except BaseException:
        capture.stop()
        raise
    return capture
