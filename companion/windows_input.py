"""Win32 mouse and keyboard input for an approved Relay session."""

import ctypes
from functools import lru_cache

from remote_input import ALT, CONTROL, KEYS, SHIFT, SHORTCUTS, InputError, tap_shortcut

WORD = ctypes.c_uint16
DWORD = ctypes.c_uint32
LONG = ctypes.c_int32
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", LONG), ("dy", LONG), ("mouseData", DWORD),
                ("dwFlags", DWORD), ("time", DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", WORD), ("wScan", WORD), ("dwFlags", DWORD),
                ("time", DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", DWORD), ("wParamL", WORD), ("wParamH", WORD)]


class INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("data",)
    _fields_ = [("type", DWORD), ("data", INPUT_UNION)]


UNAVAILABLE = "Sign in to an unlocked Windows desktop and reopen Relay to use controls. View-only screen sharing remains available."
ELEVATED = "Restart Relay without administrator privileges to use controls. View-only screen sharing remains available."
BLOCKED = "Windows blocked remote input. Focus a normal, non-elevated app and enable controls again."
KEYUP = 0x0002
EXTENDED = 0x0001
UNICODE = 0x0004

# Relay key values are X keysyms; Win32 virtual keys differ.
VIRTUAL_KEYS = {
    KEYS["Enter"]: 0x0D, KEYS["Backspace"]: 0x08, KEYS["Escape"]: 0x1B,
    KEYS["Tab"]: 0x09, KEYS["Delete"]: 0x2E, KEYS["Home"]: 0x24,
    KEYS["End"]: 0x23, KEYS["PageUp"]: 0x21, KEYS["PageDown"]: 0x22,
    KEYS["Left"]: 0x25, KEYS["Up"]: 0x26, KEYS["Right"]: 0x27,
    KEYS["Down"]: 0x28, CONTROL: 0x11, SHIFT: 0x10, ALT: 0x12,
}
EXTENDED_KEYS = {KEYS[name] for name in ("Delete", "Home", "End", "PageUp", "PageDown", "Left", "Up", "Right", "Down")}


@lru_cache(maxsize=1)
def user32():
    dll = ctypes.WinDLL("user32", use_last_error=True)
    dll.OpenInputDesktop.argtypes = [DWORD, ctypes.c_int, DWORD]
    dll.OpenInputDesktop.restype = ctypes.c_void_p
    dll.CloseDesktop.argtypes = [ctypes.c_void_p]
    dll.CloseDesktop.restype = ctypes.c_int
    dll.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int]
    dll.SendInput.restype = ctypes.c_uint
    return dll


def _process_is_elevated():
    get_token_info = ctypes.WinDLL("advapi32", use_last_error=True).GetTokenInformation
    get_token_info.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, DWORD, ctypes.POINTER(DWORD)]
    get_token_info.restype = ctypes.c_int
    current_process_token = ctypes.c_void_p(-4)  # GetCurrentProcessToken() pseudo-handle
    elevated, size = DWORD(), DWORD()
    token_elevation = 20
    if not get_token_info(current_process_token, token_elevation, ctypes.byref(elevated),
                          ctypes.sizeof(elevated), ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    return bool(elevated.value)


def _unavailable(code, title, detail):
    return {"controls": "unavailable", "pointer": False, "keyboard": False, "clipboard": False,
            "problems": [{"code": code, "title": title, "detail": detail}]}


def probe_windows():
    try:
        if _process_is_elevated():
            return _unavailable("windows_elevated", "Relay is running as administrator", ELEVATED)
        dll = user32()
        desktop = dll.OpenInputDesktop(0, False, 0x0001)
        if not desktop:
            raise OSError("OpenInputDesktop failed")
        dll.CloseDesktop(desktop)
    except (OSError, AttributeError):
        return _unavailable("windows_input_unavailable", "Windows input desktop unavailable", UNAVAILABLE)
    return {"controls": "available", "pointer": True, "keyboard": True,
            "clipboard": False, "problems": []}


def mouse(flags, dx=0, dy=0, data=0):
    return INPUT(type=0, mi=MOUSEINPUT(dx, dy, data & 0xffffffff, flags, 0, 0))


def keyboard(vk=0, scan=0, flags=0):
    return INPUT(type=1, ki=KEYBDINPUT(vk, scan, flags, 0, 0))


class WindowsInput:
    platform = "Windows"
    pointer = True
    keyboard = True
    text_mode = "unicode"

    def __init__(self):
        self.closed = True

    def open(self):
        problems = probe_windows()["problems"]
        if problems:
            raise InputError(problems[0]["detail"])
        self.closed = False

    def close(self):
        self.closed = True

    def send(self, events, paired=False):
        if self.closed:
            raise InputError(BLOCKED)
        values = (INPUT * len(events))(*events)
        count = user32().SendInput(len(values), values, ctypes.sizeof(INPUT))
        if count != len(values):
            if paired and count % 2:
                release = (INPUT * 1)(events[count])
                user32().SendInput(1, release, ctypes.sizeof(INPUT))
            raise InputError(BLOCKED)

    def move(self, dx, dy):
        self.send([mouse(0x0001, dx, dy)])

    def button(self, button, pressed):
        flags = {("left", True): 0x0002, ("left", False): 0x0004,
                 ("right", True): 0x0008, ("right", False): 0x0010}
        self.send([mouse(flags[(button, pressed)])])

    def click(self, button):
        down, up = (0x0002, 0x0004) if button == "left" else (0x0008, 0x0010)
        self.send([mouse(down), mouse(up)], paired=True)

    def scroll(self, steps):
        self.send([mouse(0x0800, data=-120 * steps)])

    def key_event(self, symbol, up=False):
        vk = VIRTUAL_KEYS.get(symbol, symbol - 32 if ord("a") <= symbol <= ord("z") else symbol)
        return keyboard(vk, flags=(EXTENDED if symbol in EXTENDED_KEYS else 0) | (KEYUP if up else 0))

    def key(self, symbol):
        self.send([self.key_event(symbol), self.key_event(symbol, True)], paired=True)

    def shortcut(self, name):
        modifiers, symbol = SHORTCUTS[name]
        tap_shortcut(modifiers, lambda key: self.send([self.key_event(key)]),
                     lambda key: self.send([self.key_event(key, True)]), lambda: self.key(symbol))

    def validate_text(self, text):
        # parse_actions already validates UTF-8 and rejects embedded NULs.
        return None

    def text(self, text):
        events = []
        for char in text.replace("\r\n", "\n").replace("\r", "\n"):
            if char in "\n\t":
                symbol = KEYS["Enter"] if char == "\n" else KEYS["Tab"]
                events.extend((self.key_event(symbol), self.key_event(symbol, True)))
            else:
                encoded = char.encode("utf-16-le")
                for index in range(0, len(encoded), 2):
                    code = int.from_bytes(encoded[index:index + 2], "little")
                    events.extend((keyboard(scan=code, flags=UNICODE), keyboard(scan=code, flags=UNICODE | KEYUP)))
        self.send(events, paired=True)
