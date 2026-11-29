import asyncio
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import secrets
import threading
import time
import unittest

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, InvalidStatus

from browser import Dashboard, Handler as DashboardHandler
from internet import InternetApproval
from relay_service import Relay
from server import Pairing, Rejected


class InvitationTests(unittest.TestCase):
    def test_invitation_requires_secret_and_desktop_approval(self):
        pairing = Pairing()
        secret = secrets.token_urlsafe(32)
        invitation = InternetApproval(pairing, secret, time.monotonic() + 60)
        with self.assertRaises(Rejected) as wrong:
            invitation.request(secrets.token_urlsafe(32), "Test phone")
        self.assertEqual(wrong.exception.status, 403)
        self.assertIsNone(pairing.snapshot()["pending"])

        request = invitation.request(secret, "Test phone")
        self.assertEqual(pairing.check(request), {"status": "pending"})
        self.assertEqual(pairing.snapshot()["pending"][2], "Over the internet")
        with self.assertRaises(Rejected) as replay:
            invitation.request(secret, "Test phone")
        self.assertEqual(replay.exception.status, 410)

        pairing.decide(request, True)
        token = pairing.check(request)["token"]
        invitation.close()
        with self.assertRaises(Rejected):
            pairing.session_action(token)

    def test_expired_invitation_cannot_request_approval(self):
        pairing = Pairing()
        secret = secrets.token_urlsafe(32)
        invitation = InternetApproval(pairing, secret, time.monotonic() - 1)
        with self.assertRaises(Rejected) as expired:
            invitation.request(secret, "Test phone")
        self.assertEqual(expired.exception.status, 410)
        self.assertIsNone(pairing.snapshot()["pending"])


class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.token = secrets.token_hex(32)
        self.relay = Relay(self.token)
        self.server = await serve(self.relay.handle, "127.0.0.1", 0, process_request=self.relay.check_upgrade)
        self.port = self.server.sockets[0].getsockname()[1]
        self.room = secrets.token_urlsafe(32)

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()

    def url(self, role):
        return f"ws://127.0.0.1:{self.port}/v1/{role}/{self.room}"

    async def test_host_authentication_and_unknown_room(self):
        with self.assertRaises(InvalidStatus) as unauthorized:
            async with connect(self.url("host"), proxy=None):
                self.fail("Host registered without credentials")
        self.assertEqual(unauthorized.exception.response.status_code, 403)
        with self.assertRaises(InvalidStatus) as unknown:
            async with connect(self.url("join"), proxy=None):
                self.fail("Phone joined without an invitation")
        self.assertEqual(unknown.exception.response.status_code, 404)

    async def test_forwards_one_phone_and_closes_other_end(self):
        headers = {"Authorization": f"Bearer {self.token}"}
        async with connect(self.url("host"), additional_headers=headers, proxy=None) as host:
            self.assertEqual(await asyncio.wait_for(host.recv(), 2), "ready")
            async with connect(self.url("join"), proxy=None) as phone:
                self.assertEqual(await asyncio.wait_for(host.recv(), 2), "paired")
                self.assertEqual(await asyncio.wait_for(phone.recv(), 2), "paired")
                async with connect(self.url("join"), proxy=None) as second:
                    with self.assertRaises(ConnectionClosed):
                        await asyncio.wait_for(second.recv(), 2)
                await phone.send(b"phone tunnel bytes")
                self.assertEqual(await asyncio.wait_for(host.recv(), 2), b"phone tunnel bytes")
                await host.send(b"desktop tunnel bytes")
                self.assertEqual(await asyncio.wait_for(phone.recv(), 2), b"desktop tunnel bytes")
                await host.close()
                await asyncio.wait_for(phone.wait_closed(), 2)


class DashboardKeepAliveTests(unittest.TestCase):
    def test_browser_http11_keepalive_and_binary_frame_upload(self):
        pairing = Pairing()
        dashboard = Dashboard(pairing, "127.0.0.1:8765", None, "0" * 64)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), DashboardHandler)
        httpd.dashboard = dashboard
        httpd.origin = f"http://127.0.0.1:{httpd.server_port}"
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        request_id = pairing.request(pairing.snapshot()["code"], "Phone", "127.0.0.1")
        pairing.decide(request_id, True)
        share = pairing.start_screen(request_id)

        client = HTTPConnection("127.0.0.1", httpd.server_port, timeout=2)
        self.addCleanup(client.close)
        headers = {
            "Host": f"127.0.0.1:{httpd.server_port}",
            "Origin": httpd.origin,
            "Authorization": f"Bearer {dashboard.token}",
            "X-Relay-Key": share,
        }
        client.request("POST", "/api/screen/frame", body=b"\xff\xd8jpeg\xff\xd9", headers={
            **headers,
            "Content-Type": "image/jpeg",
        })
        resp1 = client.getresponse()
        body1 = json.loads(resp1.read())
        self.assertEqual(resp1.status, 200)
        self.assertEqual(body1["codec"], "jpeg")
        sock1 = client.sock

        client.request("POST", "/api/screen/frame", body=b"", headers={
            **headers,
            "Content-Type": "application/octet-stream",
        })
        resp2 = client.getresponse()
        self.assertEqual(resp2.status, 200)
        resp2.read()
        self.assertIs(client.sock, sock1)


if __name__ == "__main__":
    unittest.main()
