"""macOS backend tests: key table, Quartz event encoding, window selection,
capture geometry and frame conversion.

Real Quartz/ScreenCaptureKit calls are replaced by a fake module; these tests
do not post input or capture the screen. Live behavior is verified separately
in a desktop session with the game open.
"""

import ast
from pathlib import Path
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MACOS = sys.platform == "darwin"
if MACOS:
    import numpy as np

    from lumine2_client.env import macos_capture, macos_desktop, macos_input
    from lumine2_client.model.action_protocol import FORMAT_MAPPING


def windows_key_table():
    """Read windows_input.KEYBOARD_MAPPING without importing it."""
    source = (ROOT / "lumine2_client/env/windows_input.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "KEYBOARD_MAPPING":
            return {key.value: value for key, value in zip(node.value.keys, node.value.values, strict=True)}
    raise AssertionError("KEYBOARD_MAPPING not found")


class FakePoint:
    def __init__(self, x, y):
        self.x, self.y = x, y


class FakeQuartz:
    kCGWindowListOptionAll = 0
    kCGWindowListOptionOnScreenOnly = 1
    kCGWindowListOptionIncludingWindow = 8
    kCGWindowListExcludeDesktopElements = 16
    kCGNullWindowID = 0
    kCGWindowNumber = "kCGWindowNumber"
    kCGWindowOwnerPID = "kCGWindowOwnerPID"
    kCGWindowOwnerName = "kCGWindowOwnerName"
    kCGWindowName = "kCGWindowName"
    kCGWindowLayer = "kCGWindowLayer"
    kCGWindowBounds = "kCGWindowBounds"
    kCGWindowAlpha = "kCGWindowAlpha"
    kCGWindowIsOnscreen = "kCGWindowIsOnscreen"

    kCGEventLeftMouseDown = 1
    kCGEventLeftMouseUp = 2
    kCGEventRightMouseDown = 3
    kCGEventRightMouseUp = 4
    kCGEventMouseMoved = 5
    kCGEventLeftMouseDragged = 6
    kCGEventRightMouseDragged = 7
    kCGEventOtherMouseDown = 25
    kCGEventOtherMouseUp = 26
    kCGEventOtherMouseDragged = 27
    kCGMouseButtonLeft = 0
    kCGMouseButtonRight = 1
    kCGMouseButtonCenter = 2
    kCGMouseEventDeltaX = 4
    kCGMouseEventDeltaY = 5
    kCGMouseEventClickState = 1
    kCGScrollEventUnitLine = 1
    kCGHIDEventTap = 0
    kCGEventSourceStateHIDSystemState = 1
    kCGEventFlagMaskAlphaShift = 0x00010000

    def __init__(self):
        self.posted = []
        self.pointer = (100.0, 100.0)
        self.displays = {
            3: (0.0, 0.0, 3440.0, 1440.0),
            4: (3440.0, -407.0, 1440.0, 2560.0),
        }
        self.windows_on_screen = []
        self.windows_all = []
        self.screen_access = True
        self.requested_screen = False
        self.source_flags = 0
        self.key_state = {}
        self.window_queries = []

    def set_windows(self, windows, all_windows=None):
        self.windows_on_screen = list(windows)
        self.windows_all = list(windows if all_windows is None else all_windows)

    def CGWindowListCopyWindowInfo(self, options, window_id):
        self.window_queries.append((options, window_id))
        if options & self.kCGWindowListOptionIncludingWindow:
            return [win for win in self.windows_all
                    if int(win.get(self.kCGWindowNumber, -1)) == int(window_id)]
        if options & self.kCGWindowListOptionOnScreenOnly:
            return self.windows_on_screen
        return self.windows_all


    def CGGetActiveDisplayList(self, count, arrays, actual):
        return 0, tuple(self.displays), len(self.displays)

    def CGDisplayBounds(self, display_id):
        x, y, w, h = self.displays[display_id]
        return SimpleNamespace(origin=FakePoint(x, y), size=SimpleNamespace(width=w, height=h))

    def CGPreflightScreenCaptureAccess(self):
        return self.screen_access

    def CGRequestScreenCaptureAccess(self):
        self.requested_screen = True
        return False

    def CGEventSourceFlagsState(self, state):
        return self.source_flags

    def CGEventSourceKeyState(self, state, code):
        return bool(self.key_state.get(code, False))

    def CGWarpMouseCursorPosition(self, point):
        self.pointer = (float(point[0]), float(point[1]))
        return 0

    def CGEventCreate(self, source):
        return {"kind": "null"}

    def CGEventGetLocation(self, event):
        return FakePoint(*self.pointer)

    def CGEventCreateKeyboardEvent(self, source, code, pressed):
        return {"kind": "key", "code": code, "pressed": bool(pressed), "flags": 0}

    def CGEventCreateMouseEvent(self, source, event_type, position, button):
        return {"kind": "mouse", "type": event_type, "position": tuple(position),
                "button": button, "flags": 0, "fields": {}}

    def CGEventCreateScrollWheelEvent(self, source, units, count, clicks):
        return {"kind": "scroll", "units": units, "count": count, "clicks": clicks, "flags": 0}

    def CGEventSetFlags(self, event, flags):
        event["flags"] = flags

    def CGEventSetIntegerValueField(self, event, field, value):
        event.setdefault("fields", {})[field] = value

    def CGEventPost(self, tap, event):
        self.posted.append(event)


class FakeImageQuartz:
    def CGImageGetWidth(self, image):
        return image.width

    def CGImageGetHeight(self, image):
        return image.height

    def CGImageGetBytesPerRow(self, image):
        return image.row_bytes

    def CGImageGetDataProvider(self, image):
        return image

    def CGDataProviderCopyData(self, provider):
        return provider.data


def _window(number, pid, name, layer=0, bounds=(0, 0, 3440, 1440), alpha=1.0):
    return {
        "kCGWindowNumber": number,
        "kCGWindowOwnerPID": pid,
        "kCGWindowOwnerName": name,
        "kCGWindowName": name,
        "kCGWindowLayer": layer,
        "kCGWindowAlpha": alpha,
        "kCGWindowBounds": {"X": bounds[0], "Y": bounds[1],
                            "Width": bounds[2], "Height": bounds[3]},
    }


@unittest.skipUnless(MACOS, "macOS backend")
class KeyTableTests(unittest.TestCase):
    def test_key_names_match_the_windows_table(self):
        self.assertEqual(set(macos_input.KEYBOARD_MAPPING), set(windows_key_table()))

    def test_every_protocol_key_and_button_is_supported(self):
        buttons = {"LMB", "RMB", "MMB"}
        for name in set(FORMAT_MAPPING.values()) - buttons:
            self.assertIn(name, macos_input.KEYBOARD_MAPPING)
        self.assertEqual(set(macos_input.MOUSE_BUTTONS), {"left", "middle", "right"})

    def test_modifier_codes_cover_both_sides(self):
        for key in ("shift", "shiftright", "ctrl", "ctrlright", "alt", "altright",
                    "win", "winright"):
            self.assertIn(macos_input.KEYBOARD_MAPPING[key], macos_input.MODIFIER_FLAGS)


@unittest.skipUnless(MACOS, "macOS backend")
class InputTests(unittest.TestCase):
    def setUp(self):
        self.q = FakeQuartz()
        patcher = patch.object(macos_input, "QUARTZ", self.q)
        patcher.start()
        self.addCleanup(patcher.stop)
        macos_input._held_keys.clear()
        macos_input._held_buttons.clear()
        macos_input._position = None

    def test_key_events_track_modifier_flags(self):
        self.assertTrue(macos_input.set_key("w", True))
        self.assertTrue(macos_input.set_key("shift", True))
        self.assertTrue(macos_input.set_key("w", False))
        self.assertTrue(macos_input.set_key("shift", False))
        events = self.q.posted
        self.assertEqual([(e["code"], e["pressed"]) for e in events],
                         [(0x0D, True), (0x38, True), (0x0D, False), (0x38, False)])
        self.assertEqual(events[0]["flags"], 0)
        self.assertTrue(events[1]["flags"] & 0x00020000)
        self.assertTrue(events[2]["flags"] & 0x00020000)
        self.assertEqual(events[3]["flags"], 0)

    def test_unknown_key_is_refused_without_an_event(self):
        self.assertFalse(macos_input.set_key("no-such-key", True))
        self.assertEqual(self.q.posted, [])

    def test_move_mouse_posts_absolute_position_and_deltas(self):
        self.assertTrue(macos_input.move_mouse(5, -3))
        event = self.q.posted[-1]
        self.assertEqual(event["type"], self.q.kCGEventMouseMoved)
        self.assertEqual(event["position"], (105.0, 97.0))
        self.assertEqual(event["fields"], {self.q.kCGMouseEventDeltaX: 5,
                                           self.q.kCGMouseEventDeltaY: -3})

    def test_move_mouse_clamps_pointer_but_keeps_deltas(self):
        self.q.pointer = (-5.0, 10.0)
        self.assertTrue(macos_input.move_mouse(-10, 0))
        event = self.q.posted[-1]
        self.assertEqual(event["position"], (0.0, 10.0))
        self.assertEqual(event["fields"][self.q.kCGMouseEventDeltaX], -10)

    def test_held_button_changes_move_event_to_drag(self):
        self.assertTrue(macos_input.set_mouse_button("right", True))
        down = self.q.posted[-1]
        self.assertEqual(down["type"], self.q.kCGEventRightMouseDown)
        self.assertEqual(down["button"], self.q.kCGMouseButtonRight)
        self.assertEqual(down["fields"][self.q.kCGMouseEventClickState], 1)
        self.assertTrue(macos_input.move_mouse(2, 0))
        drag = self.q.posted[-1]
        self.assertEqual(drag["type"], self.q.kCGEventRightMouseDragged)
        self.assertEqual(drag["position"], (102.0, 100.0))
        self.assertTrue(macos_input.set_mouse_button("right", False))
        self.assertEqual(self.q.posted[-1]["type"], self.q.kCGEventRightMouseUp)

    def test_middle_button_uses_other_mouse_events(self):
        self.assertTrue(macos_input.set_mouse_button("middle", True))
        self.assertEqual(self.q.posted[-1]["type"], self.q.kCGEventOtherMouseDown)
        self.assertEqual(self.q.posted[-1]["button"], self.q.kCGMouseButtonCenter)

    def test_scroll_posts_line_units(self):
        self.assertTrue(macos_input.scroll(2))
        event = self.q.posted[-1]
        self.assertEqual(event["kind"], "scroll")
        self.assertEqual(event["units"], self.q.kCGScrollEventUnitLine)
        self.assertEqual(event["clicks"], 2)

    def test_close_device_releases_held_inputs(self):
        macos_input.set_key("w", True)
        macos_input.set_mouse_button("left", True)
        self.q.posted.clear()
        macos_input.close_device()
        self.assertEqual([(e["kind"], e["pressed"] if e["kind"] == "key" else e["type"])
                          for e in self.q.posted],
                         [("key", False), ("mouse", self.q.kCGEventLeftMouseUp)])
        self.assertEqual(macos_input._held_keys, set())
        self.assertEqual(macos_input._held_buttons, set())

    def test_missing_accessibility_permission_is_explained(self):
        prompted = []
        with patch.object(macos_input, "_accessibility_trusted", return_value=False), \
                patch.object(macos_input, "_prompt_accessibility", lambda: prompted.append(True)):
            with self.assertRaisesRegex(RuntimeError, "Accessibility"):
                macos_input.open_device()
        self.assertEqual(prompted, [True])


@unittest.skipUnless(MACOS, "macOS backend")
class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.q = FakeQuartz()
        for module in (macos_desktop, macos_input):
            patcher = patch.object(module, "QUARTZ", self.q)
            patcher.start()
            self.addCleanup(patcher.stop)
        macos_input._position = None
        self.addCleanup(setattr, macos_input, "_position", None)

    def test_foreground_window_skips_system_layers(self):
        self.q.set_windows([
            _window(1, 10, "Window Server", layer=24, bounds=(0, 0, 3440, 30)),
            _window(2, 20, "Dock", layer=20, bounds=(0, 0, 3440, 1440)),
            _window(42, 200, "World of Warcraft", bounds=(0, 0, 3440, 1440)),
        ])
        self.assertEqual(macos_desktop.foreground_window(), 42)
        self.assertEqual(macos_desktop.foreground_game_window(), (42, 200))

    def test_window_lookup_and_activation_metadata(self):
        self.q.set_windows([_window(42, 200, "World of Warcraft", bounds=(0, 0, 3440, 1440))])
        self.assertTrue(macos_desktop.window_exists(42))
        self.assertFalse(macos_desktop.window_exists(99))
        self.assertEqual(macos_desktop.window_title(42), "World of Warcraft")
        self.assertEqual(macos_desktop.window_bounds(42), (0.0, 0.0, 3440.0, 1440.0))
        self.assertEqual(macos_desktop.window_title(99), "")

    def test_window_lookups_use_the_single_window_query(self):
        self.q.set_windows([_window(42, 200, "World of Warcraft")])
        self.q.window_queries.clear()
        for _ in range(4):
            macos_desktop.window_exists(42)
            macos_desktop.window_bounds(42)
            macos_desktop.window_title(42)
        self.assertTrue(self.q.window_queries)
        for options, window_id in self.q.window_queries:
            self.assertTrue(options & self.q.kCGWindowListOptionIncludingWindow)
            self.assertEqual(window_id, 42)

    def test_process_matching_handles_mac_truncation_and_cmdline(self):
        match = macos_desktop._process_matches
        self.assertTrue(match("World of Warcraft", ["/Applications/World of Warcraft.app/x"], "world of warcraft"))
        self.assertTrue(match("Cyberpunk2077.e", ["/Applications/Cyberpunk2077.exe"], "cyberpunk2077.exe"))
        self.assertTrue(match("short", ["/path/to/Game"], "game"))
        self.assertFalse(match("Finder", ["/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder"], "world of warcraft"))

    def test_find_game_windows_matches_running_process(self):
        class Process:
            def __init__(self, pid, info):
                self.pid, self.info = pid, info

        processes = [
            Process(200, {"name": "World of Warcra", "cmdline": ["/Applications/WoW.app/Contents/MacOS/World of Warcraft"], "exe": None}),
            Process(300, {"name": "World of Warcraft Launcher", "cmdline": ["/Applications/WoWLauncher"], "exe": None}),
        ]
        self.q.set_windows([
            _window(42, 200, "World of Warcraft"),
            _window(43, 300, "World of Warcraft Launcher"),
        ])
        with patch("psutil.process_iter", return_value=processes):
            windows = macos_desktop.find_game_windows("World of Warcraft")
        self.assertEqual(windows, [(200, 42)])

    def test_find_game_windows_ignores_helper_windows_and_finds_other_space_window(self):
        class Process:
            pid = 200
            info = {"name": "World of Warcraft",
                    "cmdline": ["/Applications/World of Warcraft.app/Contents/MacOS/World of Warcraft"],
                    "exe": None}

        helper = _window(2228, 200, "Wow", bounds=(0, 0, 3440, 30))
        main = _window(2233, 200, "World of Warcraft", bounds=(494, 31, 1720, 748))
        self.q.set_windows([helper], all_windows=[helper, main])
        with patch("psutil.process_iter", return_value=[Process()]):
            self.assertEqual(macos_desktop.find_game_windows("World of Warcraft"), [(200, 2233)])

    def test_foreground_window_skips_small_wow_helper_windows(self):
        helper = _window(2228, 200, "Wow", bounds=(0, 0, 3440, 30))
        main = _window(2233, 200, "World of Warcraft", bounds=(494, 31, 1720, 748))
        self.q.set_windows([helper, main])
        self.assertEqual(macos_desktop.foreground_window(), 2233)

    def test_pointer_confinement_and_centering(self):
        self.q.set_windows([_window(42, 200, "World of Warcraft", bounds=(0, 0, 3440, 1440))])
        self.q.pointer = (5000.0, 5000.0)
        self.assertTrue(macos_desktop.confine_pointer(42))
        self.assertEqual(self.q.pointer, (3431.0, 1431.0))
        self.assertTrue(macos_desktop.center_pointer(42))
        self.assertEqual(self.q.pointer, (1719.5, 719.5))
        self.assertFalse(macos_desktop.confine_pointer(42))  # already inside

    def test_window_focus_state_uses_the_foreground_window(self):
        self.q.set_windows([
            _window(42, 200, "World of Warcraft"),
            _window(43, 300, "Terminal"),
        ])
        self.q.window_queries.clear()
        self.assertEqual(macos_desktop.window_focus_state(42), "focused")
        # The focused path needs only the on-screen list, never a single-window query.
        self.assertEqual(len(self.q.window_queries), 1)
        self.assertFalse(self.q.window_queries[0][0] & self.q.kCGWindowListOptionIncludingWindow)
        self.assertEqual(macos_desktop.window_focus_state(43), "unfocused")
        self.assertEqual(macos_desktop.window_focus_state(99), "missing")

    def test_window_focus_state_reports_hidden_versus_closed_window(self):
        game = _window(42, 200, "World of Warcraft")
        terminal = _window(43, 300, "Terminal")
        self.q.set_windows([terminal], all_windows=[terminal, game])
        self.assertEqual(macos_desktop.window_focus_state(42), "unfocused")
        self.q.set_windows([terminal], all_windows=[terminal])
        self.assertEqual(macos_desktop.window_focus_state(42), "missing")

    def test_foreground_window_skips_tiny_wow_helper_windows(self):
        helper = _window(2228, 200, "Wow", bounds=(0, 0, 1920, 30))
        main = _window(4148, 200, "World of Warcraft", bounds=(44, 31, 1869, 811))
        self.q.set_windows([helper, main])
        self.assertEqual(macos_desktop.foreground_window(), 4148)

    def test_stop_chord_and_capslock_state(self):
        pressed, close = macos_desktop.stop_chord_reader()
        self.assertFalse(pressed())
        self.q.key_state = {0x6F: True, 0x3B: True}
        self.assertTrue(pressed())
        self.q.key_state = {0x6F: True}
        self.assertFalse(pressed())
        close()
        self.q.source_flags = self.q.kCGEventFlagMaskAlphaShift
        self.assertTrue(macos_desktop.capslock_on())
        self.q.source_flags = 0
        self.assertFalse(macos_desktop.capslock_on())

    def test_screen_recording_permission_is_required(self):
        self.q.screen_access = False
        with patch.object(macos_capture, "QUARTZ", self.q):
            with self.assertRaisesRegex(RuntimeError, "Screen Recording"):
                macos_capture._require_screen_recording()
        self.assertTrue(self.q.requested_screen)


class CaptureGeometryTests(unittest.TestCase):
    @unittest.skipUnless(MACOS, "macOS backend")
    def test_crop_rect_maps_points_to_pixels(self):
        rect = macos_capture.crop_rect((100, 50, 800, 600), (0, 0, 3440, 1440), 1, 1, (1440, 3440, 4))
        self.assertEqual(rect, (100, 50, 900, 650))
        rect = macos_capture.crop_rect((100, 50, 800, 600), (0, 0, 3440, 1440), 2, 2, (2880, 6880, 4))
        self.assertEqual(rect, (200, 100, 1800, 1300))

    @unittest.skipUnless(MACOS, "macOS backend")
    def test_crop_rect_handles_secondary_display_and_clipping(self):
        rect = macos_capture.crop_rect((3440, 0, 1440, 2560), (3440, -407, 1440, 2560), 1, 1, (2560, 1440, 4))
        self.assertEqual(rect, (0, 407, 1440, 2560))
        self.assertIsNone(macos_capture.crop_rect((10, 10, 30, 30), (0, 0, 3440, 1440), 1, 1, (1440, 3440, 4)))
        self.assertIsNone(macos_capture.crop_rect((5000, 5000, 100, 100), (0, 0, 3440, 1440), 1, 1, (1440, 3440, 4)))

    @unittest.skipUnless(MACOS, "macOS backend")
    def test_image_conversion_drops_row_padding(self):
        image = SimpleNamespace(
            width=2, height=2, row_bytes=12,
            data=bytes([1, 2, 3, 255, 4, 5, 6, 255, 9, 9, 9, 9,
                        7, 8, 9, 255, 10, 11, 12, 255, 9, 9, 9, 9]),
        )
        array = macos_capture._image_to_array(image, FakeImageQuartz())
        self.assertEqual(array.shape, (2, 2, 4))
        self.assertEqual(array[0, 0].tolist(), [1, 2, 3, 255])
        self.assertEqual(array[1, 1].tolist(), [10, 11, 12, 255])

    @unittest.skipUnless(MACOS, "macOS backend")
    def test_select_display_uses_monitor_index_order(self):
        class Display:
            def __init__(self, display_id):
                self._id = display_id

            def displayID(self):
                return self._id

        displays = [Display(3), Display(4)]
        order = [{"display_id": 3}, {"display_id": 4}]
        self.assertEqual(macos_capture.select_display(displays, order, 2).displayID(), 4)
        with self.assertRaisesRegex(RuntimeError, "out of range"):
            macos_capture.select_display(displays, order, 3)


@unittest.skipUnless(MACOS, "macOS backend")
class CaptureLoopTests(unittest.TestCase):
    def _image(self):
        return SimpleNamespace(width=1, height=1, row_bytes=4, data=bytes([1, 2, 3, 255]))

    def test_capture_loop_stores_frames_and_stops(self):
        got = threading.Event()
        stored, errors, closed = [], [], []

        def store(frame, **kwargs):
            stored.append((frame.copy(), kwargs))
            got.set()

        image_quartz = FakeImageQuartz()
        with patch.object(macos_capture, "QUARTZ", image_quartz), \
                patch.object(macos_capture, "_grab_image", lambda f, c: self._image()), \
                patch.object(macos_capture, "CAPTURE_FPS", 200), \
                patch.object(macos_capture, "FIRST_FRAME_SECONDS", 2):
            capture = macos_capture.Capture(
                None, None, display_rect=(0, 0, 1, 1), scale_x=1, scale_y=1, width=1, height=1,
                store_frame=store, capture_failed=errors.append,
                capture_closed=lambda: closed.append(True), stop_event=threading.Event())
            capture.start()
            self.assertTrue(got.wait(2))
            capture.stop()
        self.assertEqual(errors, [])
        self.assertTrue(stored)
        self.assertEqual(stored[0][1].keys(), {"captured_monotonic"})
        self.assertEqual(stored[0][0].tolist(), [[[1, 2, 3, 255]]])
        self.assertEqual(closed, [True])
        self.assertFalse(capture._thread.is_alive())

    def test_capture_failure_is_reported_before_countdown(self):
        errors = []

        def fail(filter_, config):
            raise RuntimeError("boom")

        with patch.object(macos_capture, "QUARTZ", FakeImageQuartz()), \
                patch.object(macos_capture, "_grab_image", fail):
            capture = macos_capture.Capture(
                None, None, display_rect=(0, 0, 1, 1), scale_x=1, scale_y=1, width=1, height=1,
                store_frame=lambda frame, **kw: None, capture_failed=errors.append,
                capture_closed=lambda: None, stop_event=threading.Event())
            with self.assertRaisesRegex(RuntimeError, "could not start: boom"):
                capture.start()
            capture.stop()
        self.assertEqual(len(errors), 1)
        self.assertIn("boom", str(errors[0]))


@unittest.skipUnless(MACOS, "macOS backend")
class CropHookTests(unittest.TestCase):
    def test_game_env_focus_hook_avoids_window_list_scan(self):
        from lumine2_client.env import game_env

        class Desktop:
            def window_focus_state(self, window):
                return "focused" if window == 42 else "missing"

            def window_exists(self, window):
                raise AssertionError("window_exists must not be called with the hook")

            def foreground_window(self):
                raise AssertionError("foreground_window must not be called with the hook")

        env = object.__new__(game_env.GeneralGameEnv)
        env.game_hwnd = 42
        with patch.object(game_env, "desktop", Desktop()):
            self.assertEqual(env._window_focus_state(), "focused")
            env.game_hwnd = 43
            self.assertEqual(env._window_focus_state(), "missing")

    def test_game_env_uses_desktop_crop_hook(self):
        from lumine2_client.env import game_env

        class Desktop:
            def crop_frame_to_window(self, frame, window):
                self.window = window
                return frame[:2, :3].copy()

        desktop = Desktop()
        env = object.__new__(game_env.GeneralGameEnv)
        env.crop_to_window = True
        env.game_hwnd = 42
        with patch.object(game_env, "desktop", desktop):
            cropped = env._crop_frame_to_window(np.zeros((4, 6, 4), dtype=np.uint8))
            self.assertEqual(cropped.shape, (2, 3, 4))
            self.assertEqual(desktop.window, 42)
            env.crop_to_window = False
            frame = np.zeros((4, 6, 4), dtype=np.uint8)
            self.assertIs(env._crop_frame_to_window(frame), frame)


if __name__ == "__main__":
    unittest.main()
