"""Session input actions shared by the encrypted LAN and internet transports."""

import os
import sys


INPUT_VERSION = 1
POINTER_SCALE = 10_000
HOLD_SECONDS = 2.5
TEXT_BYTES = 512
KEY_TEXT_LIMIT = 80
KEYS = {
    "Enter": 0xff0d, "Backspace": 0xff08, "Escape": 0xff1b,
    "Tab": 0xff09, "Delete": 0xffff, "Home": 0xff50, "End": 0xff57,
    "PageUp": 0xff55, "PageDown": 0xff56,
    "Left": 0xff51, "Up": 0xff52, "Right": 0xff53, "Down": 0xff54,
}
CONTROL = 0xffe3
SHIFT = 0xffe1
ALT = 0xffe9
SHORTCUTS = {
    "copy": ((CONTROL,), ord("c")), "paste": ((CONTROL,), ord("v")),
    "select-all": ((CONTROL,), ord("a")), "undo": ((CONTROL,), ord("z")),
    "redo": ((CONTROL, SHIFT), ord("z")), "save": ((CONTROL,), ord("s")),
    "find": ((CONTROL,), ord("f")), "address": ((CONTROL,), ord("l")),
    "switch-app": ((ALT,), KEYS["Tab"]), "paste-terminal": ((CONTROL, SHIFT), ord("v")),
}


def tap_shortcut(modifiers, press, release, tap):
    """Always attempt every modifier release, even after partial injection failure."""
    pressed = []
    try:
        for modifier in modifiers:
            pressed.append(modifier)
            press(modifier)
        tap()
    finally:
        failure = None
        for modifier in reversed(pressed):
            try:
                release(modifier)
            except InputError as error:
                failure = error
        if failure:
            raise failure



class InputError(Exception):
    pass


class InvalidInput(InputError):
    pass


def detect_session_type(environ=None):
    if sys.platform == "win32":
        return "windows"
    env = os.environ if environ is None else environ
    explicit = (env.get("XDG_SESSION_TYPE") or "").strip().lower()
    if explicit and explicit != "unspecified":
        return explicit
    if env.get("WAYLAND_DISPLAY"):
        return "wayland"
    if env.get("DISPLAY"):
        return "x11"
    return "unknown"


def probe_desktop(timeout=2.0, environ=None):
    """Detect the desktop session and control capabilities non-interactively."""
    session_type = detect_session_type(environ)
    if session_type == "windows":
        from windows_input import WindowsInput, probe_windows

        result = probe_windows()
        return {
            "sessionType": "windows",
            "sessionLabel": "Windows",
            "backend": WindowsInput if result["controls"] != "unavailable" else None,
            **result,
        }
    if session_type == "wayland":
        from wayland_input import WaylandInput, probe_wayland

        result = probe_wayland(timeout=timeout)
        return {
            "sessionType": "wayland",
            "sessionLabel": "Wayland",
            "backend": WaylandInput if result["controls"] != "unavailable" else None,
            **result,
        }
    if session_type == "x11":
        from x11_input import X11Input, probe_x11

        result = probe_x11(environ=environ)
        return {
            "sessionType": "x11",
            "sessionLabel": "X11",
            "backend": X11Input if result["controls"] != "unavailable" else None,
            **result,
        }
    label = session_type.upper() if session_type == "tty" else "Unknown"
    return {
        "sessionType": session_type,
        "sessionLabel": label,
        "backend": None,
        "controls": "unavailable",
        "pointer": False,
        "keyboard": False,
        "clipboard": False,
        "problems": [{
            "code": "unsupported_session",
            "title": f"Unsupported desktop session ({session_type})",
            "detail": "Start Relay from an X11 or Wayland desktop session to use remote controls. View-only screen sharing remains available if your browser supports screen capture.",
        }],
    }


def desktop_input(capabilities=None):
    if capabilities is not None:
        return capabilities.get("backend")
    return probe_desktop().get("backend")


def parse_actions(actions):
    if not isinstance(actions, list) or not 1 <= len(actions) <= 6:
        raise InvalidInput("Send between one and six input actions.")
    parsed = []
    for action in actions:
        if not isinstance(action, dict):
            raise InvalidInput("Invalid input action.")
        kind = action.get("type")
        if kind == "move":
            dx, dy = action.get("dx"), action.get("dy")
            if all(type(value) is int and -4096 <= value <= 4096 for value in (dx, dy)):
                parsed.append((kind, dx, dy))
                continue
        elif kind in ("point", "tap-point"):
            x, y = action.get("x"), action.get("y")
            if all(type(value) is int and 0 <= value <= POINTER_SCALE for value in (x, y)):
                parsed.append((kind, x, y))
                continue
        elif kind == "scroll":
            steps = action.get("steps")
            if type(steps) is int and 0 < abs(steps) <= 6:
                parsed.append((kind, steps))
                continue
        elif kind == "click":
            button = action.get("button")
            if button in ("left", "right"):
                parsed.append((kind, button))
                continue
        elif kind == "key":
            key = action.get("key")
            if isinstance(key, str) and key in KEYS:
                parsed.append((kind, KEYS[key]))
                continue
        elif kind == "shortcut":
            name = action.get("name")
            if isinstance(name, str) and name in SHORTCUTS:
                parsed.append((kind, name))
                continue
        elif kind == "text":
            value = action.get("text")
            if isinstance(value, str) and "\0" not in value:
                try:
                    if 0 < len(value.encode("utf-8")) <= TEXT_BYTES:
                        parsed.append((kind, value))
                        continue
                except UnicodeError:
                    pass
            raise InvalidInput("Compose up to 512 bytes of text per send.")
        elif kind in ("drag-start", "drag-end", "drag-keepalive"):
            parsed.append((kind,))
            continue
        raise InvalidInput("Invalid input action.")
    return parsed


class InputGrant:
    def __init__(self, backend):
        self.backend = backend
        self.state = "starting"
        self.message = "Approve remote control in the laptop’s desktop dialog." if backend.platform == "Wayland" else ""
        self.key = ""
        self.held_until = None

    def status(self, phone=False):
        enabled = self.state == "enabled"
        result = {
            "state": self.state, "message": self.message, "platform": self.backend.platform,
            "pointer": enabled and self.backend.pointer, "keyboard": enabled and self.backend.keyboard,
            "text": self.backend.text_mode if enabled else "",
            "keys": list(KEYS) if enabled and self.backend.keyboard else [],
            "shortcuts": list(SHORTCUTS) if enabled and self.backend.keyboard and callable(getattr(self.backend, "shortcut", None)) else [],
        }
        if phone and enabled:
            result["key"] = self.key
        return result

    def apply(self, actions, now, bounds=None):
        # Check the whole batch before injecting anything.
        held = self.held_until is not None
        for kind, *values in actions:
            if kind in ("text", "key", "shortcut"):
                if not self.backend.keyboard:
                    raise InvalidInput("The laptop did not grant keyboard access.")
                if kind == "shortcut" and not callable(getattr(self.backend, "shortcut", None)):
                    raise InvalidInput("This desktop does not support shortcuts.")
                if kind == "text":
                    self.backend.validate_text(values[0])
            elif not self.backend.pointer:
                raise InvalidInput("The laptop did not grant pointer access.")
            if kind in ("point", "tap-point") and bounds is None:
                raise InvalidInput("Direct taps are unavailable for this screen share.")
            if kind == "drag-start":
                held = True
            elif kind == "drag-end":
                held = False
            elif kind == "drag-keepalive" and not held:
                raise InvalidInput("The drag ended. Start a new drag to continue.")

        for kind, *values in actions:
            if kind == "drag-start":
                if self.held_until is None:
                    self.held_until = now + HOLD_SECONDS
                    self.backend.button("left", True)
                else:
                    self.held_until = now + HOLD_SECONDS
            elif kind == "drag-end":
                self.release()
            elif kind == "drag-keepalive":
                self.held_until = now + HOLD_SECONDS
            elif kind == "click":
                if values[0] != "left" or self.held_until is None:
                    self.backend.click(*values)
            elif kind in ("point", "tap-point"):
                self.backend.point(bounds, *values)
                if kind == "tap-point" and self.held_until is None:
                    self.backend.click("left")
                elif self.held_until is not None:
                    self.held_until = now + HOLD_SECONDS
            else:
                getattr(self.backend, kind)(*values)
                if kind == "move" and self.held_until is not None:
                    self.held_until = now + HOLD_SECONDS

    def release(self):
        if self.held_until is not None:
            self.backend.button("left", False)
            self.held_until = None

    def close(self):
        try:
            self.release()
        except InputError:
            pass
        finally:
            self.backend.close()
