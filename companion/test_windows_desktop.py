import base64
import ctypes
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import browser
import internet
from remote_input import INPUT_VERSION
from server import Pairing, Rejected
import windows_input as win


class FakeUser32:
    def __init__(self):
        self.events = []
        self.available = True
        self.short = False

    def OpenInputDesktop(self, *_args):
        return 1 if self.available else 0

    def CloseDesktop(self, _desktop):
        return 1

    def SendInput(self, count, events, size):
        assert size == ctypes.sizeof(win.INPUT)
        self.events.append([win.INPUT.from_buffer_copy(event) for event in events[:count]])
        if self.short:
            self.short = False
            return 1
        return count


class WindowsDesktopTests(unittest.TestCase):
    def setUp(self):
        self.dll = FakeUser32()
        self.patcher = patch.object(win, 'user32', return_value=self.dll)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        elevation = patch.object(win, '_process_is_elevated', return_value=False)
        self.elevated = elevation.start()
        self.addCleanup(elevation.stop)

    def connected(self):
        pairing = Pairing(input_backend=win.WindowsInput)
        request = pairing.request(pairing.snapshot()['code'], 'Phone', 'local')
        pairing.decide(request, True)
        token = pairing.check(request)['token']
        screen_key = pairing.start_screen(request)
        pairing.screen(token, None, 0, input_version=INPUT_VERSION)
        pairing.publish_screen(screen_key, base64.b64encode(b'\xff\xd8test\xff\xd9').decode())
        self.addCleanup(pairing.disconnect)
        return pairing, token, screen_key

    def enable(self, pairing, screen_key):
        pairing.set_input(screen_key, True)
        deadline = time.monotonic() + 1
        while pairing.session.input_grant.state == 'starting' and time.monotonic() < deadline:
            time.sleep(.001)
        grant = pairing.session.input_grant
        self.assertEqual(grant.state, 'enabled')
        return grant

    def test_unavailable_desktop(self):
        self.assertEqual(ctypes.sizeof(win.INPUT), 40)
        self.dll.available = False
        with patch('remote_input.sys.platform', 'win32'):
            from remote_input import probe_desktop
            caps = probe_desktop()
        self.assertEqual(caps['controls'], 'unavailable')
        self.assertIsNone(caps['backend'])
        self.assertEqual(caps['problems'][0]['code'], 'windows_input_unavailable')
        self.assertEqual(self.dll.events, [])

    def test_elevated_process_is_view_only(self):
        self.elevated.return_value = True
        with patch('remote_input.sys.platform', 'win32'):
            from remote_input import probe_desktop
            caps = probe_desktop()
        self.assertIsNone(caps['backend'])
        self.assertEqual(caps['problems'][0]['code'], 'windows_elevated')
        backend = win.WindowsInput()
        with self.assertRaisesRegex(win.InputError, 'without administrator privileges'):
            backend.open()
        self.assertTrue(backend.closed)
        self.assertEqual(self.dll.events, [])

    def test_failed_elevation_check_denies_input(self):
        self.elevated.side_effect = OSError('token query failed')
        with self.assertRaises(win.InputError):
            win.WindowsInput().open()
        self.assertEqual(self.dll.events, [])

    def test_granted_input_and_revocation(self):
        pairing, token, screen_key = self.connected()
        with self.assertRaises(Rejected):
            pairing.input_action(token, None, {'key': '', 'actions': [{'type': 'move', 'dx': 2, 'dy': 3}]})
        grant = self.enable(pairing, screen_key)
        self.assertFalse(pairing._input_status(pairing.session)['absolute'])
        actions = [{'type': 'move', 'dx': 2, 'dy': 3}, {'type': 'scroll', 'steps': -1},
                   {'type': 'key', 'key': 'Delete'}, {'type': 'shortcut', 'name': 'copy'},
                   {'type': 'text', 'text': 'é🙂'}]
        pairing.input_action(token, None, {'key': grant.key, 'actions': actions})
        self.assertEqual((self.dll.events[0][0].mi.dx, self.dll.events[0][0].mi.dy), (2, 3))
        self.assertEqual(self.dll.events[1][0].mi.mouseData, 120)
        self.assertEqual(self.dll.events[2][0].ki.dwFlags, win.EXTENDED)
        self.assertEqual(self.dll.events[5][0].ki.dwFlags, win.KEYUP)
        unicode_events = self.dll.events[-1]
        self.assertEqual([event.ki.wScan for event in unicode_events[::2]], [0xE9, 0xD83D, 0xDE42])
        self.assertTrue(all(event.ki.dwFlags == win.UNICODE for event in unicode_events[::2]))
        self.assertTrue(all(event.ki.dwFlags == win.UNICODE | win.KEYUP for event in unicode_events[1::2]))
        old_key = grant.key
        pairing.set_input(screen_key, False)
        count = len(self.dll.events)
        with self.assertRaises(Rejected):
            pairing.input_action(token, None, {'key': old_key, 'actions': actions})
        self.assertEqual(len(self.dll.events), count)

    def test_partial_input_releases_and_revokes(self):
        pairing, token, screen_key = self.connected()
        grant = self.enable(pairing, screen_key)
        self.dll.short = True
        with self.assertRaises(Rejected) as failure:
            pairing.input_action(token, None, {'key': grant.key, 'actions': [{'type': 'key', 'key': 'Delete'}]})
        self.assertEqual(failure.exception.status, 503)
        self.assertEqual(self.dll.events[1][0].ki.dwFlags, win.EXTENDED | win.KEYUP)
        self.assertEqual(grant.state, 'failed')
        self.assertTrue(pairing.snapshot()['sharing'])

    def test_windows_lan_uses_only_active_physical_adapters(self):
        with patch('browser.sys.platform', 'win32'), \
             patch.object(browser.subprocess, 'run') as powershell, \
             patch.object(browser, 'default_address', return_value='10.8.0.9') as routed:
            powershell.return_value.stdout = b'192.168.1.42\r\n192.168.2.10\r\n'
            self.assertEqual(browser.local_address(), '192.168.1.42')
            routed.return_value = '192.168.2.10'
            self.assertEqual(browser.local_address(), '192.168.2.10')
            powershell.return_value.stdout = b''
            self.assertIsNone(browser.local_address())
            powershell.side_effect = subprocess.TimeoutExpired('powershell', 5)
            self.assertIsNone(browser.local_address())

    def test_config_and_lan_failure(self):
        with tempfile.TemporaryDirectory(prefix='relay settings ') as directory:
            with patch('browser.sys.platform', 'win32'), \
                 patch.dict(os.environ, {'LOCALAPPDATA': directory, 'RELAY_PUBLIC_URL': 'wss://example.com'}):
                config = internet.InternetConfig('wss://example.com', 'a' * 32)
                internet.save_config(config)
                internet.save_config(config)
                self.assertEqual(internet.load_config().host_token, 'a' * 32)
                Path(directory, 'Relay Desktop', 'internet.json').unlink()
                def opener(url):
                    parsed = urlsplit(url)
                    client = HTTPConnection(parsed.hostname, parsed.port, timeout=2)
                    headers = {'Authorization': 'Bearer ' + parsed.fragment}
                    client.request('GET', '/api/state', headers=headers)
                    response = client.getresponse()
                    state = json.loads(response.read())
                    self.assertFalse(state['compatibility']['lanAvailable'])
                    self.assertEqual(state['relay'], 'wss://example.com')
                    headers.update({'Origin': f'http://{parsed.netloc}', 'Content-Type': 'application/json'})
                    client.request('POST', '/api/stop', body='{}', headers=headers)
                    self.assertEqual(client.getresponse().status, 200)
                    client.close()
                    return True
                with patch.object(browser, 'local_address', return_value='192.168.1.1'), \
                     patch.object(browser, 'PairingServer', side_effect=OSError('blocked')), \
                     patch.object(browser, 'launch_browser', side_effect=opener):
                    browser.main()


if __name__ == '__main__':
    unittest.main()
