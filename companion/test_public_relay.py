"""Public enrollment, isolation, persistence, and revocation checks."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import ssl
import tempfile
import unittest
from unittest.mock import patch

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, InvalidStatus

from internet import InternetConfig, load_config, save_config
from relay_service import DeviceStore, Relay


class PublicRelayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = str(Path(self.directory.name) / 'devices.sqlite3')
        self.store = DeviceStore(self.path)
        self.addCleanup(self.store.db.close)
        self.relay = Relay(devices=self.store)
        self.server = await serve(self.relay.handle, '127.0.0.1', 0,
                                  process_request=self.relay.check_upgrade, max_size=32768)
        self.origin = 'ws://127.0.0.1:' + str(self.server.sockets[0].getsockname()[1])

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()

    async def enroll(self):
        async with connect(self.origin + '/v1/register', proxy=None) as socket:
            await socket.send(json.dumps({'version': 1}))
            return json.loads(await socket.recv())

    async def host(self, device, room=None):
        return await connect(self.origin + '/v1/host/' + (room or secrets.token_urlsafe(32)),
                             additional_headers={'Authorization': 'Bearer ' + device['token']}, proxy=None)

    async def test_companion_enrolls_over_verified_tls_and_reuses_credential(self):
        from server import make_identity
        context, _ = make_identity("127.0.0.1", self.directory.name)
        trust = ssl.create_default_context(cafile=str(Path(self.directory.name) / "certificate.pem"))
        tls_server = await serve(self.relay.handle, "127.0.0.1", 0, ssl=context,
                                 process_request=self.relay.check_upgrade)
        try:
            origin = "wss://127.0.0.1:" + str(tls_server.sockets[0].getsockname()[1])
            def trusted_connect(*args, **kwargs):
                return connect(*args, ssl=trust, **kwargs)
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": self.directory.name}), patch("internet.connect", trusted_connect):
                config = InternetConfig(origin)
                await config.enroll()
                self.assertEqual(self.store.owner(config.host_token), config.device)
                saved = load_config()
                await saved.enroll()
                self.assertEqual(saved.host_token, config.host_token)
                self.assertEqual(len(self.relay.registrations), 1)
        finally:
            tls_server.close()
            await tls_server.wait_closed()

    async def test_registration_persistence_and_private_local_storage(self):
        device = await self.enroll()
        other = DeviceStore(self.path)
        try:
            self.assertEqual(other.owner(device['token']), device['device'])
            self.assertNotIn(device['token'].encode(), Path(self.path).read_bytes())
        finally:
            other.db.close()
        with patch.dict(os.environ, {'XDG_CONFIG_HOME': self.directory.name}):
            config = InternetConfig('wss://example.com:8443', device['token'], device['device'])
            save_config(config)
            self.assertEqual(load_config().host_token, device['token'])
            self.assertEqual((Path(self.directory.name) / 'relay/internet.json').stat().st_mode & 0o777, 0o600)

    async def test_two_rooms_are_isolated_and_revocation_closes_both_ends(self):
        first, second = await self.enroll(), await self.enroll()
        room1, room2 = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        async with await self.host(first, room1) as host1, await self.host(second, room2) as host2:
            self.assertEqual(await host1.recv(), 'ready')
            self.assertEqual(await host2.recv(), 'ready')
            async with connect(self.origin + '/v1/join/' + room1, proxy=None) as phone1, connect(self.origin + '/v1/join/' + room2, proxy=None) as phone2:
                for socket in (host1, host2, phone1, phone2):
                    self.assertEqual(await socket.recv(), 'paired')
                await phone1.send(b'first')
                await phone2.send(b'second')
                self.assertEqual(await host1.recv(), b'first')
                self.assertEqual(await host2.recv(), b'second')
                admin = DeviceStore(self.path)
                admin.revoke(first['device'])
                admin.db.close()
                await asyncio.wait_for(phone1.wait_closed(), 3)
                await phone2.send(b'still alive')
                self.assertEqual(await host2.recv(), b'still alive')
        with self.assertRaises(InvalidStatus) as error:
            await self.host(first)
        self.assertEqual(error.exception.response.status_code, 403)

    async def test_one_room_per_device_and_capacity(self):
        device, second = await self.enroll(), await self.enroll()
        self.relay.max_rooms = 1
        async with await self.host(device) as host:
            self.assertEqual(await host.recv(), 'ready')
            for credential in (device, second):
                async with await self.host(credential) as denied:
                    with self.assertRaises(ConnectionClosed):
                        await denied.recv()
                    self.assertEqual(denied.close_code, 1013)

    async def test_registration_rate_limit_cannot_be_bypassed_by_untrusted_header(self):
        for _ in range(5):
            await self.enroll()
        with self.assertRaises(InvalidStatus) as error:
            async with connect(self.origin + '/v1/register', proxy=None,
                               additional_headers={'X-Forwarded-For': '203.0.113.10'}):
                self.fail('Rate limit bypassed')
        self.assertEqual(error.exception.response.status_code, 429)

    async def test_unsupported_registration_creates_no_credential(self):
        async with connect(self.origin + '/v1/register', proxy=None) as socket:
            await socket.send('{"version": 2}')
            with self.assertRaises(ConnectionClosed):
                await socket.recv()
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM devices').fetchone()[0], 0)
