# Compact keyboard in Relay 0.8.0

Update the companion and Android Preview to 0.8.0. Keep the current Preview signing
key so Android can update Preview without uninstalling it. Server changes are not
needed: all transports carry the same input actions.

The main grid contains Esc, Tab, Delete, Backspace, Enter, four arrows, and More.
More reveals Home, End, Page Up/Down and these fixed shortcuts:

| Label | Combination |
|---|---|
| Copy | Ctrl+C |
| Paste | Ctrl+V |
| Select all | Ctrl+A |
| Undo | Ctrl+Z |
| Redo | Ctrl+Shift+Z |
| Save | Ctrl+S |
| Find | Ctrl+F |
| Address | Ctrl+L |
| Switch | Alt+Tab |
| Paste T. | Ctrl+Shift+V |

The focused laptop app determines the effect. Ctrl+C can interrupt a terminal
process; Paste T. is intended for Linux terminals. Paste uses the laptop clipboard,
not the phone clipboard. Redo shortcuts vary between apps.

Keys use 36dp visible height inside a 48dp touch cell and 12sp labels. Main grids
adapt up to five columns; shortcuts use up to three columns. More stays in the
existing scrollable control panel rather than enlarging it. Navigation and More
remain available with the mobile IME and fullscreen. Tapping shortcuts keeps the
local draft; Enter/Send continues clearing only the local draft.
In landscape with the IME open, the top and bottom bars temporarily hide to leave
room for the scrollable keys. Dismiss the IME using Android's keyboard-hide control
to restore those bars.

## Protocol and compatibility

Single keys retain the existing key action. New names are Tab, Delete, Home, End,
PageUp, PageDown. Shortcuts use a fixed allowlist:

```json
{"type":"shortcut","name":"paste-terminal"}
```

No arbitrary modifier-down operation is accepted. X11 and Wayland validate and
execute a chord with release cleanup in reverse order, including partial failure.
Keyboard permission is required; pointer permission alone cannot execute a chord.

Input status adds keys and shortcuts arrays. Older clients ignore them. The new
Android client disables new keys/shortcuts when the companion does not advertise
support. Old Enter/Backspace/Esc/arrows remain available on older companions.

## Validation

```sh
.venv/bin/python -m unittest discover -s companion -v
node web/test-auto-connect.cjs
node web/test-rtc.cjs
scripts/test-android-keyboard.sh
```

The Android check requires a disposable emulator with Preview installed. It checks
Enter behavior, capability gating, shortcut payloads, draft preservation, More,
and button dimensions. A physical phone and desktop apps still need manual testing
for app-specific shortcut behavior, IME layout, and real portal permissions.
