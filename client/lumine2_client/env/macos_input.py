"""macOS keyboard and relative mouse input through Quartz HID events.

Events are posted at the HID tap, so they reach the focused application like
hardware events. Posting requires Accessibility permission for the process
running the client (System Settings -> Privacy & Security -> Accessibility).
Key names match windows_input.KEYBOARD_MAPPING and address physical key
positions through macOS virtual key codes.
"""

import threading

# Resolved lazily so tests can substitute a fake Quartz module.
QUARTZ = None


def _quartz():
    global QUARTZ
    if QUARTZ is None:
        import Quartz
        QUARTZ = Quartz
    return QUARTZ


MOUSE_BUTTONS = {"left": 0, "middle": 2, "right": 1}

# macOS virtual key codes (ANSI layout). Keys without a Mac equivalent map to
# the nearest PC-style key: PrintScreen -> F13, ScrollLock -> F14, Pause -> F15,
# Insert -> Help/Insert, Apps -> Contextual Menu.
KEYBOARD_MAPPING = {
    'escape': 0x35,
    'esc': 0x35,
    'f1': 0x7A,
    'f2': 0x78,
    'f3': 0x63,
    'f4': 0x76,
    'f5': 0x60,
    'f6': 0x61,
    'f7': 0x62,
    'f8': 0x64,
    'f9': 0x65,
    'f10': 0x6D,
    'f11': 0x67,
    'f12': 0x6F,
    'printscreen': 0x69,
    'prntscrn': 0x69,
    'prtsc': 0x69,
    'prtscr': 0x69,
    'scrolllock': 0x6B,
    'pause': 0x71,
    '`': 0x32,
    '1': 0x12,
    '2': 0x13,
    '3': 0x14,
    '4': 0x15,
    '5': 0x17,
    '6': 0x16,
    '7': 0x1A,
    '8': 0x1C,
    '9': 0x19,
    '0': 0x1D,
    '-': 0x1B,
    '=': 0x18,
    'backspace': 0x33,
    'insert': 0x72,
    'home': 0x73,
    'pageup': 0x74,
    'pagedown': 0x79,
    # numpad
    'numlock': 0x47,
    'divide': 0x4B,
    'multiply': 0x43,
    'subtract': 0x4E,
    'add': 0x45,
    'decimal': 0x41,
    'numpadenter': 0x4C,
    'numpad1': 0x53,
    'numpad2': 0x54,
    'numpad3': 0x55,
    'numpad4': 0x56,
    'numpad5': 0x57,
    'numpad6': 0x58,
    'numpad7': 0x59,
    'numpad8': 0x5B,
    'numpad9': 0x5C,
    'numpad0': 0x52,
    # end numpad
    'tab': 0x30,
    'q': 0x0C,
    'w': 0x0D,
    'e': 0x0E,
    'r': 0x0F,
    't': 0x11,
    'y': 0x10,
    'u': 0x20,
    'i': 0x22,
    'o': 0x1F,
    'p': 0x23,
    '[': 0x21,
    ']': 0x1E,
    '\\': 0x2A,
    'del': 0x75,
    'delete': 0x75,
    'end': 0x77,
    'capslock': 0x39,
    'a': 0x00,
    's': 0x01,
    'd': 0x02,
    'f': 0x03,
    'g': 0x05,
    'h': 0x04,
    'j': 0x26,
    'k': 0x28,
    'l': 0x25,
    ';': 0x29,
    "'": 0x27,
    'enter': 0x24,
    'return': 0x24,
    'shift': 0x38,
    'shiftleft': 0x38,
    'z': 0x06,
    'x': 0x07,
    'c': 0x08,
    'v': 0x09,
    'b': 0x0B,
    'n': 0x2D,
    'm': 0x2E,
    ',': 0x2B,
    '.': 0x2F,
    '/': 0x2C,
    'shiftright': 0x3C,
    'ctrl': 0x3B,
    'ctrlleft': 0x3B,
    'win': 0x37,
    'winleft': 0x37,
    'alt': 0x3A,
    'altleft': 0x3A,
    ' ': 0x31,
    'space': 0x31,
    'altright': 0x3D,
    'winright': 0x36,
    'apps': 0x6E,
    'ctrlright': 0x3E,
    'up': 0x7E,
    'left': 0x7B,
    'down': 0x7D,
    'right': 0x7C,
}

# CGEventFlagMask values for the modifier key codes in KEYBOARD_MAPPING.
MODIFIER_FLAGS = {
    0x38: 0x00020000, 0x3C: 0x00020000,  # shift
    0x3B: 0x00040000, 0x3E: 0x00040000,  # control
    0x3A: 0x00080000, 0x3D: 0x00080000,  # option
    0x37: 0x00100000, 0x36: 0x00100000,  # command
}

ACCESSIBILITY_HELP = (
    "Accessibility permission is required for keyboard and mouse input. Open System Settings -> "
    "Privacy & Security -> Accessibility, enable the application running the client (Terminal, iTerm "
    "or the Python launcher), then restart the client.")

_held_keys = set()
_held_buttons = set()
_position = None
_lock = threading.Lock()


def _accessibility_trusted():
    from ApplicationServices import AXIsProcessTrusted
    return bool(AXIsProcessTrusted())


def _prompt_accessibility():
    try:
        from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt
        AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})
    except Exception:
        pass


def open_device():
    """Check input permission ahead of the first event."""
    if not _accessibility_trusted():
        _prompt_accessibility()
        raise RuntimeError(ACCESSIBILITY_HELP)


def close_device():
    """Release every key and button this process still holds."""
    with _lock:
        keys = list(_held_keys)
        buttons = list(_held_buttons)
    for key in keys:
        set_key(key, False)
    for button in buttons:
        set_mouse_button(button, False)


def _flags():
    flags = 0
    for key in _held_keys:
        flags |= MODIFIER_FLAGS.get(KEYBOARD_MAPPING.get(key), 0)
    return flags


def _pointer_location(q):
    global _position
    if _position is None:
        event = q.CGEventCreate(None)
        point = q.CGEventGetLocation(event)
        _position = (float(point.x), float(point.y))
    return _position


def _display_bounds(q):
    try:
        result = q.CGGetActiveDisplayList(16, None, None)
        display_ids = result[1] or ()
        bounds = []
        for display_id in display_ids:
            rect = q.CGDisplayBounds(display_id)
            bounds.append((rect.origin.x, rect.origin.y, rect.size.width, rect.size.height))
        return bounds
    except Exception:
        return []


def _clamp_to_displays(q, x, y):
    bounds = _display_bounds(q)
    if not bounds:
        return x, y
    for bx, by, bw, bh in bounds:
        if bx <= x < bx + bw and by <= y < by + bh:
            return x, y
    # Outside every display: clamp to the closest display rectangle.
    closest = None
    for bx, by, bw, bh in bounds:
        cx = min(max(x, bx), bx + bw - 1)
        cy = min(max(y, by), by + bh - 1)
        distance = (cx - x) ** 2 + (cy - y) ** 2
        if closest is None or distance < closest[0]:
            closest = (distance, cx, cy)
    return (closest[1], closest[2]) if closest is not None else (x, y)


def pointer_location():
    """Current pointer position in global Quartz display coordinates."""
    with _lock:
        return _pointer_location(_quartz())


def warp_pointer(x, y):
    """Place the pointer at an absolute position and remember it."""
    global _position
    q = _quartz()
    point = (float(x), float(y))
    q.CGWarpMouseCursorPosition(point)
    with _lock:
        _position = point
    return True


def set_key(key, pressed):
    """Press or release one key; report whether a Quartz event was posted."""
    key = str(key).lower()
    code = KEYBOARD_MAPPING.get(key)
    if code is None:
        return False
    q = _quartz()
    with _lock:
        if pressed:
            _held_keys.add(key)
        else:
            _held_keys.discard(key)
        event = q.CGEventCreateKeyboardEvent(None, code, bool(pressed))
        if event is None:
            return False
        q.CGEventSetFlags(event, _flags())
        q.CGEventPost(q.kCGHIDEventTap, event)
    return True


def set_mouse_button(button, pressed):
    button = str(button).lower()
    if button not in MOUSE_BUTTONS:
        return False
    q = _quartz()
    with _lock:
        if pressed:
            _held_buttons.add(button)
        else:
            _held_buttons.discard(button)
        x, y = _pointer_location(q)
        if button == "left":
            event_type = q.kCGEventLeftMouseDown if pressed else q.kCGEventLeftMouseUp
            button_number = q.kCGMouseButtonLeft
        elif button == "right":
            event_type = q.kCGEventRightMouseDown if pressed else q.kCGEventRightMouseUp
            button_number = q.kCGMouseButtonRight
        else:
            event_type = q.kCGEventOtherMouseDown if pressed else q.kCGEventOtherMouseUp
            button_number = q.kCGMouseButtonCenter
        event = q.CGEventCreateMouseEvent(None, event_type, (x, y), button_number)
        if event is None:
            return False
        q.CGEventSetIntegerValueField(event, q.kCGMouseEventClickState, 1)
        q.CGEventSetFlags(event, _flags())
        q.CGEventPost(q.kCGHIDEventTap, event)
    return True


def move_mouse(dx, dy):
    """Post a relative pointer move carrying dx/dy as event deltas."""
    global _position
    dx, dy = int(dx), int(dy)
    if dx == 0 and dy == 0:
        return True
    q = _quartz()
    with _lock:
        x, y = _pointer_location(q)
        x, y = _clamp_to_displays(q, x + dx, y + dy)
        _position = (x, y)
        if "left" in _held_buttons:
            event_type, button_number = q.kCGEventLeftMouseDragged, q.kCGMouseButtonLeft
        elif "right" in _held_buttons:
            event_type, button_number = q.kCGEventRightMouseDragged, q.kCGMouseButtonRight
        elif _held_buttons:
            event_type, button_number = q.kCGEventOtherMouseDragged, q.kCGMouseButtonCenter
        else:
            event_type, button_number = q.kCGEventMouseMoved, q.kCGMouseButtonLeft
        event = q.CGEventCreateMouseEvent(None, event_type, (x, y), button_number)
        if event is None:
            return False
        q.CGEventSetIntegerValueField(event, q.kCGMouseEventDeltaX, dx)
        q.CGEventSetIntegerValueField(event, q.kCGMouseEventDeltaY, dy)
        q.CGEventSetFlags(event, _flags())
        q.CGEventPost(q.kCGHIDEventTap, event)
    return True


def scroll(clicks):
    """Post wheel detents; positive is up, matching the protocol."""
    clicks = int(clicks)
    if clicks == 0:
        return True
    q = _quartz()
    with _lock:
        event = q.CGEventCreateScrollWheelEvent(None, q.kCGScrollEventUnitLine, 1, clicks)
        if event is None:
            return False
        q.CGEventSetFlags(event, _flags())
        q.CGEventPost(q.kCGHIDEventTap, event)
    return True
