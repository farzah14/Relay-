"""Optional real XTest check in an isolated Xvfb; never touches the daily desktop."""
import os
import shutil
import subprocess
from Xlib import X, display
from remote_input import KEYS
from x11_input import X11Input


def main():
    if not shutil.which('Xvfb'):
        raise SystemExit('Xvfb is required for this optional runtime check.')
    process = subprocess.Popen(['Xvfb', '-displayfd', '1', '-screen', '0', '800x600x24', '-nolisten', 'tcp'],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    connection = backend = None
    try:
        number = process.stdout.readline().strip()
        if not number.isdigit():
            raise RuntimeError('Xvfb did not start.')
        os.environ['DISPLAY'] = ':' + number
        connection = display.Display()
        window = connection.screen().root.create_window(0, 0, 400, 200, 0, X.CopyFromParent,
                        event_mask=X.KeyPressMask | X.KeyReleaseMask)
        window.map()
        window.set_input_focus(X.RevertToParent, X.CurrentTime)
        connection.sync()
        backend = X11Input()
        backend.open()
        backend.shortcut('paste-terminal')
        backend.key(ord('a'))
        backend.shortcut('switch-app')
        for name in ('Tab','Delete','Home','End','PageUp','PageDown'):
            backend.key(KEYS[name])
        connection.sync()
        events=[]
        while connection.pending_events():
            event=connection.next_event()
            if event.type in (X.KeyPress, X.KeyRelease):events.append(event)
        presses=[event for event in events if event.type==X.KeyPress]
        letter=lambda char:connection.keysym_to_keycode(ord(char))
        assert any(e.detail==letter('v') and e.state & (X.ControlMask|X.ShiftMask)==(X.ControlMask|X.ShiftMask) for e in presses)
        assert any(e.detail==letter('a') and e.state & (X.ControlMask|X.ShiftMask|X.Mod1Mask)==0 for e in presses), 'Modifier remained held'
        assert any(e.detail==connection.keysym_to_keycode(KEYS['Tab']) and e.state & X.Mod1Mask for e in presses)
        for name in ('Delete','Home','End','PageUp','PageDown'):
            assert any(e.detail==connection.keysym_to_keycode(KEYS[name]) for e in presses), name
        print('PASS Xvfb/XTest: Ctrl+Shift+V, Alt+Tab events, navigation, and released modifiers')
    finally:
        if backend:backend.close()
        if connection:connection.close()
        process.terminate()
        process.wait(timeout=5)


if __name__=='__main__':main()
