"""XTest input and the X11 clipboard."""

import os
import threading
from select import select

from Xlib import X, Xatom, display, error
from Xlib.protocol import event

from remote_input import CONTROL, KEYS, KEY_TEXT_LIMIT, POINTER_SCALE, InputError, SHORTCUTS, tap_shortcut

SHIFT = 0xffe1


def probe_x11(environ=None):
    """Check X11 display access and the XTest extension without injecting input."""
    env = os.environ if environ is None else environ
    display_name = env.get("DISPLAY")
    if not display_name:
        return {
            "controls": "unavailable",
            "pointer": False,
            "keyboard": False,
            "clipboard": False,
            "problems": [{
                "code": "x11_no_display",
                "title": "X11 display unavailable",
                "detail": "DISPLAY is not set in this session. View-only screen sharing remains available if your browser can capture a screen.",
            }],
        }
    connection = None
    try:
        connection = display.Display(display_name)
        has_xtest = bool(connection.has_extension("XTEST"))
    except (error.DisplayError, OSError):
        return {
            "controls": "unavailable",
            "pointer": False,
            "keyboard": False,
            "clipboard": False,
            "problems": [{
                "code": "x11_display_unreachable",
                "title": "X11 display unreachable",
                "detail": "Relay could not access the X11 display. Check DISPLAY and X11 authorization. View-only screen sharing still works.",
            }],
        }
    finally:
        if connection is not None:
            try:
                connection.close()
            except (error.DisplayError, OSError):
                pass
    if not has_xtest:
        return {
            "controls": "unavailable",
            "pointer": False,
            "keyboard": False,
            "clipboard": False,
            "problems": [{
                "code": "x11_no_xtest",
                "title": "XTest extension unavailable",
                "detail": "This X11 session does not provide XTest, so remote mouse and keyboard controls are unavailable. View-only screen sharing still works.",
            }],
        }
    return {
        "controls": "available",
        "pointer": True,
        "keyboard": True,
        "clipboard": True,
        "problems": [],
    }


class X11Clipboard:
    def __init__(self):
        self.lock = threading.Lock()
        self.connection = display.Display()
        root = self.connection.screen().root
        self.window = root.create_window(0, 0, 1, 1, 0, X.CopyFromParent)
        self.selection = self.connection.intern_atom("CLIPBOARD")
        self.targets = self.connection.intern_atom("TARGETS")
        self.utf8 = self.connection.intern_atom("UTF8_STRING")
        self.mime = self.connection.intern_atom("text/plain;charset=utf-8")
        self.text = ""
        self.failed = False
        threading.Thread(target=self.serve, daemon=True).start()

    def publish(self, text):
        with self.lock:
            if self.failed:
                raise InputError("The X11 clipboard is unavailable.")
            self.text = text
            self.window.set_selection_owner(self.selection, X.CurrentTime)
            if self.connection.get_selection_owner(self.selection) != self.window:
                raise InputError("Relay could not update the X11 clipboard.")

    def serve(self):
        try:
            while True:
                select([self.connection.fileno()], [], [], 0.2)
                with self.lock:
                    while self.connection.pending_events():
                        request = self.connection.next_event()
                        if request.type == X.SelectionRequest:
                            self.transfer(request)
                    self.connection.flush()
        except (error.DisplayError, OSError):
            with self.lock:
                self.failed = True

    def transfer(self, request):
        target = request.target
        prop = request.property or target
        formats = [self.targets, self.utf8, self.mime]
        if all(ord(char) <= 255 for char in self.text):
            formats.append(Xatom.STRING)
        if target == self.targets:
            request.requestor.change_property(prop, Xatom.ATOM, 32, formats)
        elif target in formats:
            encoding = "latin-1" if target == Xatom.STRING else "utf-8"
            request.requestor.change_property(prop, target, 8, self.text.encode(encoding))
        else:
            prop = X.NONE
        request.requestor.send_event(event.SelectionNotify(
            time=request.time, requestor=request.requestor, selection=request.selection,
            target=target, property=prop,
        ))


class X11Input:
    platform = "X11"
    pointer = True
    keyboard = True
    text_mode = "clipboard"
    clipboard = None

    def __init__(self):
        self.connection = None

    @property
    def closed(self):
        return self.connection is None

    def open(self):
        try:
            connection = display.Display()
            if not connection.has_extension("XTEST"):
                connection.close()
                raise InputError("This X11 session does not provide XTest.")
            self.connection = connection
        except (error.DisplayError, OSError) as failure:
            raise InputError("Relay could not access the X11 desktop.") from failure

    def close(self):
        if self.connection:
            try:
                self.connection.close()
            except (error.DisplayError, OSError):
                pass
            self.connection = None

    def fake(self, event_type, detail=0, **options):
        try:
            self.connection.xtest_fake_input(event_type, detail, **options)
            self.connection.sync()
        except (error.DisplayError, error.XError, OSError) as failure:
            raise InputError("The X11 input connection ended.") from failure

    def move(self, dx, dy):
        self.fake(X.MotionNotify, 1, x=dx, y=dy)

    def screen_bounds(self, capture_width, capture_height):
        try:
            if self.connection.screen_count() != 1 or not self.connection.has_extension("RANDR"):
                return None
            root = self.connection.screen().root
            monitors = root.xrandr_get_monitors(True).monitors
            if len(monitors) != 1:
                return None
            monitor = monitors[0]
            width, height = monitor.width_in_pixels, monitor.height_in_pixels
            if not (0 < width <= 32768 and 0 < height <= 32768
                    and 0 <= monitor.x <= 32768 - width and 0 <= monitor.y <= 32768 - height):
                return None
            # GDM scaling and capture resizing can round the aspect ratio.
            if abs(capture_width * height - capture_height * width) > max(width, height):
                return None
            return monitor.name, monitor.x, monitor.y, width, height
        except (error.DisplayError, error.XError, AttributeError, OSError):
            return None

    def point(self, bounds, x, y):
        _, left, top, width, height = bounds
        self.fake(X.MotionNotify, root=self.connection.screen().root,
                  x=left + round(x * (width - 1) / POINTER_SCALE),
                  y=top + round(y * (height - 1) / POINTER_SCALE))

    def button(self, button, pressed):
        self.fake(X.ButtonPress if pressed else X.ButtonRelease, {"left": 1, "right": 3}[button])

    def click(self, button):
        try:
            self.button(button, True)
        finally:
            self.button(button, False)

    def scroll(self, steps):
        button = 5 if steps > 0 else 4
        for _ in range(abs(steps)):
            try:
                self.fake(X.ButtonPress, button)
            finally:
                self.fake(X.ButtonRelease, button)

    def keycode(self, symbol):
        code = self.connection.keysym_to_keycode(symbol)
        if not code:
            raise InputError("The laptop keyboard layout does not provide this key.")
        return code

    def tap(self, code):
        try:
            self.fake(X.KeyPress, code)
        finally:
            self.fake(X.KeyRelease, code)

    def key(self, symbol):
        self.tap(self.keycode(symbol))

    def shortcut(self, name):
        modifiers, symbol = SHORTCUTS[name]
        codes = [self.keycode(modifier) for modifier in modifiers]
        code = self.keycode(symbol)
        tap_shortcut(codes, lambda value: self.fake(X.KeyPress, value),
                     lambda value: self.fake(X.KeyRelease, value), lambda: self.tap(code))

    def validate_text(self, text):
        pass

    def _type_ascii(self, text):
        if len(text) > KEY_TEXT_LIMIT or any(not (" " <= char <= "~" or char == "\n") for char in text):
            return False
        sequence = []
        shift_code = None
        for char in text:
            symbol = KEYS["Enter"] if char == "\n" else ord(char)
            match = next(((code, index) for code, index in self.connection.keysym_to_keycodes(symbol) if index in (0, 1)), None)
            if match is None:
                return False
            code, index = match
            if index == 1 and shift_code is None:
                shift_code = self.connection.keysym_to_keycode(SHIFT)
                if not shift_code:
                    return False
            sequence.append((code, index == 1))
        for code, shifted in sequence:
            if shifted:
                try:
                    self.fake(X.KeyPress, shift_code)
                    self.tap(code)
                finally:
                    self.fake(X.KeyRelease, shift_code)
            else:
                self.tap(code)
        return True

    def text(self, text):
        if self._type_ascii(text):
            return
        control, v = self.keycode(CONTROL), self.keycode(ord("v"))
        try:
            if self.clipboard is None or self.clipboard.failed:
                X11Input.clipboard = X11Clipboard()
            self.clipboard.publish(text)
        except (error.DisplayError, error.XError, OSError) as failure:
            raise InputError("The X11 clipboard is unavailable.") from failure
        try:
            self.fake(X.KeyPress, control)
            self.tap(v)
        finally:
            self.fake(X.KeyRelease, control)
