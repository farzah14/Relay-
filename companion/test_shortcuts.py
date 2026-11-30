import unittest
from remote_input import ALT, CONTROL, SHIFT, KEYS, SHORTCUTS, InputGrant, InputError, InvalidInput, parse_actions, tap_shortcut
from x11_input import X11Input
from wayland_input import WaylandInput


class ShortcutTests(unittest.TestCase):
    def test_valid_and_unknown_keys_and_shortcuts(self):
        for name in ('Tab','Delete','Home','End','PageUp','PageDown'):
            self.assertEqual(parse_actions([{'type':'key','key':name}]), [('key',KEYS[name])])
        self.assertEqual(parse_actions([{'type':'shortcut','name':'copy'}]), [('shortcut','copy')])
        for name in ('arbitrary',None,{},''):
            with self.assertRaises(InvalidInput):parse_actions([{'type':'shortcut','name':name}])

    def test_shortcuts_need_keyboard_permission(self):
        class Backend:
            platform='Wayland';keyboard=False;pointer=True;text_mode=''
            def shortcut(self,name):raise AssertionError('Must not execute')
        grant=InputGrant(Backend())
        with self.assertRaises(InvalidInput):grant.apply([('shortcut','copy')],0)
        self.assertEqual(grant.status()['shortcuts'],[])

    def test_x11_chord_order_and_release_after_failure(self):
        backend=X11Input();backend.keycode=lambda symbol:symbol
        events=[]
        backend.fake=lambda kind,code:events.append((kind,code))
        backend.shortcut('paste-terminal')
        from Xlib import X
        self.assertEqual(events,[(X.KeyPress,CONTROL),(X.KeyPress,SHIFT),(X.KeyPress,ord('v')),
                                 (X.KeyRelease,ord('v')),(X.KeyRelease,SHIFT),(X.KeyRelease,CONTROL)])
        events.clear()
        def fail(kind,code):
            events.append((kind,code))
            if kind==X.KeyPress and code==ord('z'):raise InputError('Injection failed')
        backend.fake=fail
        with self.assertRaises(InputError):backend.shortcut('redo')
        self.assertEqual(events[-3:],[(X.KeyRelease,ord('z')),(X.KeyRelease,SHIFT),(X.KeyRelease,CONTROL)])

    def test_wayland_switch_and_failure_release(self):
        backend=WaylandInput();events=[]
        backend._send=lambda commands:events.extend(command[2] for command in commands)
        backend.shortcut('switch-app')
        self.assertEqual(events,[(ALT,1),(KEYS['Tab'],1),(KEYS['Tab'],0),(ALT,0)])
        events.clear()
        def fail(commands):
            for _,_,values in commands:
                events.append(values)
                if values==(ord('v'),1):raise InputError('Permission ended')
        backend._send=fail
        with self.assertRaises(InputError):backend.shortcut('paste-terminal')
        self.assertEqual(events[-2:],[(SHIFT,0),(CONTROL,0)])

    def test_all_modifiers_get_release_attempt_even_if_one_release_fails(self):
        events=[]
        def release(value):
            events.append(value)
            if value==SHIFT:raise InputError('Release failed')
        with self.assertRaises(InputError):tap_shortcut((CONTROL,SHIFT),lambda value:None,release,lambda:None)
        self.assertEqual(events,[SHIFT,CONTROL])
