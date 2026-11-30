"""Input and clipboard through the Wayland desktop's Remote Desktop portal."""

import asyncio
import concurrent.futures
import os
import secrets
import threading

from dbus_next import Message, MessageType, Variant
from dbus_next.aio import MessageBus
from dbus_next.errors import DBusError, InvalidAddressError

from remote_input import CONTROL, KEYS, KEY_TEXT_LIMIT, InputError, InvalidInput, SHORTCUTS, tap_shortcut


PORTAL = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
REMOTE = "org.freedesktop.portal.RemoteDesktop"
CLIPBOARD = "org.freedesktop.portal.Clipboard"
REQUEST = "org.freedesktop.portal.Request"
SESSION = "org.freedesktop.portal.Session"
DBUS = "org.freedesktop.DBus"
MIME_TYPES = ["text/plain;charset=utf-8", "text/plain", "UTF8_STRING"]
KEYBOARD, POINTER = 1, 2


class ClipboardUnavailable(InputError):
    pass


class WaylandInput:
    platform = "Wayland"

    def __init__(self):
        self.ready = concurrent.futures.Future()
        self.stopping = threading.Event()
        self.loop = None
        self.task = None
        self.cancelled = False
        self.bus = None
        self.owner = PORTAL
        self.session = None
        self.response = None
        self.pointer = False
        self.keyboard = False
        self.text_mode = ""
        self.selection = b""

    @property
    def closed(self):
        return self.stopping.is_set()

    def open(self):
        threading.Thread(target=lambda: asyncio.run(self._run()), daemon=True).start()
        try:
            self.ready.result(70)
        except concurrent.futures.TimeoutError as error:
            raise InputError("The desktop permission request timed out. Enable controls to try again.") from error

    def close(self):
        if self.closed:
            return
        self.stopping.set()
        if self.loop is not None:
            try:
                self.loop.call_soon_threadsafe(self._cancel)
            except RuntimeError:
                pass

    def _cancel(self):
        if self.task and not self.task.done() and not self.cancelled:
            self.cancelled = True
            self.task.cancel()

    async def _run(self):
        self.loop = asyncio.get_running_loop()
        self.task = asyncio.current_task()
        failure = None
        try:
            if self.closed:
                return
            self.bus = await MessageBus(negotiate_unix_fd=True).connect()
            await self._start()
            self.ready.set_result(None)
            await self.bus.wait_for_disconnect()
        except asyncio.CancelledError:
            pass
        except InputError as error:
            failure = error
        except asyncio.TimeoutError:
            failure = InputError("The desktop permission request timed out. Enable controls to try again.")
        except (DBusError, InvalidAddressError, OSError, EOFError, KeyError, ValueError):
            failure = InputError("The Wayland Remote Desktop portal is unavailable.")
        finally:
            self.stopping.set()
            if not self.ready.done():
                self.ready.set_exception(failure or InputError("The desktop permission request ended."))
            if self.bus:
                try:
                    if self.session:
                        await self._call(SESSION, "Close", path=self.session)
                except (InputError, OSError, EOFError, asyncio.TimeoutError):
                    pass
                finally:
                    self.bus.disconnect()

    async def _call(self, interface, member, signature="", body=None, *, path=PATH, destination=None):
        message = Message(destination=destination or self.owner, path=path, interface=interface,
                          member=member, signature=signature, body=body or [])
        reply = await asyncio.wait_for(self.bus.call(message), 2)
        if reply.message_type == MessageType.ERROR:
            raise InputError("The desktop portal declined the request.")
        return reply

    async def _start(self):
        reply = await self._call(DBUS + ".Properties", "Get", "ss", [REMOTE, "AvailableDeviceTypes"])
        types = reply.body[0].value & (KEYBOARD | POINTER)
        if not types:
            raise InputError("The Wayland portal offers no pointer or keyboard controls.")
        # Bind signals and later calls to the same portal instance.
        self.owner = reply.sender
        self.bus.add_message_handler(self._signal)
        for interface in (REQUEST, SESSION, CLIPBOARD):
            await self._call(DBUS, "AddMatch", "s", [f"type='signal',sender='{self.owner}',interface='{interface}'"],
                             path="/org/freedesktop/DBus", destination=DBUS)

        token = "relay_" + secrets.token_hex(12)
        sender = self.bus.unique_name[1:].replace(".", "_")
        self.session = f"{PATH}/session/{sender}/{token}"
        created = await self._request("CreateSession", "", [], {"session_handle_token": Variant("s", token)})
        self.session = created["session_handle"].value
        await self._request("SelectDevices", "o", [self.session], {"types": Variant("u", types)})
        if types & KEYBOARD:
            try:
                await self._call(CLIPBOARD, "RequestClipboard", "oa{sv}", [self.session, {}])
            except (InputError, asyncio.TimeoutError):
                pass
        result = await self._request("Start", "os", [self.session, ""], {})
        devices = result.get("devices", Variant("u", 0)).value
        self.pointer = bool(devices & POINTER)
        self.keyboard = bool(devices & KEYBOARD)
        if not self.pointer and not self.keyboard:
            raise InputError("The laptop did not grant pointer or keyboard access.")
        if self.keyboard:
            clipboard = result.get("clipboard_enabled", Variant("b", False)).value
            self.text_mode = "clipboard" if clipboard else "keys"

    async def _request(self, method, signature, arguments, options):
        token = "relay_" + secrets.token_hex(12)
        sender = self.bus.unique_name[1:].replace(".", "_")
        path = f"{PATH}/request/{sender}/{token}"
        waiter = self.loop.create_future()
        self.response = (path, waiter)
        try:
            options["handle_token"] = Variant("s", token)
            reply = await self._call(REMOTE, method, signature + "a{sv}", [*arguments, options])
            path = reply.body[0]
            self.response = (path, waiter)
            code, result = await asyncio.wait_for(waiter, 60)
            if code == 1:
                raise InputError("Desktop permission was declined or dismissed.")
            if code != 0:
                raise InputError("The desktop portal could not start remote control.")
            return result
        except (asyncio.CancelledError, asyncio.TimeoutError):
            try:
                await self._call(REQUEST, "Close", path=path)
            except (InputError, OSError, EOFError, asyncio.TimeoutError):
                pass
            raise
        finally:
            self.response = None

    def _signal(self, signal):
        if signal.message_type != MessageType.SIGNAL or signal.sender != self.owner:
            return
        if (signal.interface == REQUEST and signal.member == "Response" and self.response
                and signal.path == self.response[0] and not self.response[1].done()):
            self.response[1].set_result(signal.body)
        elif signal.interface == SESSION and signal.member == "Closed" and signal.path == self.session:
            self.close()
        elif (signal.interface == CLIPBOARD and signal.member == "SelectionTransfer"
              and signal.body[0] == self.session):
            _, mime, serial = signal.body
            asyncio.create_task(self._write_selection(mime, serial, self.selection))

    async def _write_selection(self, mime, serial, selection):
        success = False
        try:
            if mime in MIME_TYPES:
                result = await self._call(CLIPBOARD, "SelectionWrite", "ou", [self.session, serial])
                fd = result.unix_fds[result.body[0]]
                try:
                    os.set_blocking(fd, False)
                    success = os.write(fd, selection) == len(selection)
                finally:
                    os.close(fd)
        except (InputError, OSError, EOFError, IndexError, asyncio.TimeoutError):
            pass
        try:
            await self._call(CLIPBOARD, "SelectionWriteDone", "oub", [self.session, serial, success])
        except (InputError, OSError, EOFError, asyncio.TimeoutError):
            pass

    def _send(self, commands, selection=None):
        if self.closed:
            raise InputError("Wayland desktop permission ended.")
        future = asyncio.run_coroutine_threadsafe(self._notify(commands, selection), self.loop)
        try:
            future.result(2.5)
        except (concurrent.futures.TimeoutError, concurrent.futures.CancelledError, DBusError, OSError, EOFError) as error:
            future.cancel()
            raise InputError("The Wayland input connection ended.") from error

    async def _notify(self, commands, selection):
        if selection is not None:
            self.selection = selection
            try:
                await self._call(CLIPBOARD, "SetSelection", "oa{sv}", [
                    self.session, {"mime_types": Variant("as", MIME_TYPES)},
                ])
            except InputError as error:
                raise ClipboardUnavailable() from error
        for name, signature, values in commands:
            await self._call(REMOTE, name, "oa{sv}" + signature, [self.session, {}, *values])

    def move(self, dx, dy):
        self._send([("NotifyPointerMotion", "dd", (float(dx), float(dy)))])

    def scroll(self, steps):
        self._send([("NotifyPointerAxisDiscrete", "ui", (0, steps))])

    @staticmethod
    def _button(button, pressed):
        return ("NotifyPointerButton", "iu", ({"left": 272, "right": 273}[button], int(pressed)))

    def button(self, button, pressed):
        self._send([self._button(button, pressed)])

    def click(self, button):
        self._send([self._button(button, True), self._button(button, False)])

    @staticmethod
    def _key(symbol, pressed):
        return ("NotifyKeyboardKeysym", "iu", (symbol, int(pressed)))

    def key(self, symbol):
        try:
            self._send([self._key(symbol, True)])
        finally:
            self._send([self._key(symbol, False)])

    def shortcut(self, name):
        modifiers, symbol = SHORTCUTS[name]
        tap_shortcut(modifiers, lambda value: self._send([self._key(value, True)]),
                     lambda value: self._send([self._key(value, False)]), lambda: self.key(symbol))

    def validate_text(self, text):
        if self.text_mode == "keys":
            if any(not (" " <= char <= "~" or char == "\n") for char in text):
                raise InvalidInput("This desktop can type ASCII letters, digits, punctuation, spaces and newlines.")
            if len(text) > KEY_TEXT_LIMIT:
                raise InvalidInput("Compose up to 80 characters in this desktop’s keyboard mode.")

    def text(self, text):
        direct = len(text) <= KEY_TEXT_LIMIT and all(" " <= char <= "~" or char == "\n" for char in text)
        if not direct and self.text_mode == "clipboard":
            try:
                self._send([self._key(CONTROL, True), self._key(ord("v"), True),
                            self._key(ord("v"), False), self._key(CONTROL, False)], text.encode())
                return
            except ClipboardUnavailable:
                self.text_mode = "keys"
                self.validate_text(text)
        symbols = [KEYS["Enter"] if char == "\n" else ord(char) for char in text]
        self._send([self._key(symbol, pressed) for symbol in symbols for pressed in (True, False)])
