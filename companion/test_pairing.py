import base64
import json
import ssl
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

from server import CODE_LIFETIME, MAX_INCORRECT_CODES, SESSION_LIFETIME, Pairing, PairingServer, make_identity


class PairingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cls.context, _ = make_identity("127.0.0.1", cls.directory.name)
        certificate = Path(cls.directory.name, "certificate.pem")
        cls.trust = ssl.create_default_context(cafile=certificate)

    def setUp(self):
        self.now = 100
        self.pairing = Pairing(lambda: self.now)
        self.server = PairingServer("127.0.0.1", 0, self.context, self.pairing)
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True,
        )
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def post(self, path, body, token=None, trust=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        address = f"https://127.0.0.1:{self.server.server_port}"
        request = Request(address + path, data=json.dumps(body).encode(), headers=headers)
        opener = build_opener(ProxyHandler({}), HTTPSHandler(context=trust or self.trust))
        try:
            with opener.open(request, timeout=2) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def request(self, code=None):
        if code is None:
            code = self.pairing.snapshot()["code"]
        return self.post("/pair/request", {"code": code, "device": "Test Android"})

    def request_id(self):
        status, response = self.request()
        self.assertEqual(status, 200)
        return response["request"]

    def approve(self, request_id):
        self.pairing.decide(request_id, True)
        status, response = self.post("/pair/check", {"request": request_id})
        self.assertEqual(status, 200)
        self.assertEqual(response["status"], "approved")
        return response["token"]

    def test_approval_and_desktop_disconnect(self):
        pending = self.request_id()
        self.assertEqual(self.post("/pair/check", {"request": pending}), (200, {"status": "pending"}))
        self.assertEqual(self.post("/session/status", {}, "wrong-token")[0], 401)
        self.assertEqual(self.request()[0], 409)
        token = self.approve(pending)
        self.assertEqual(self.post("/session/status", {}, token), (200, {"status": "connected"}))
        self.assertEqual(self.request()[0], 409)
        self.pairing.disconnect()
        self.assertEqual(self.post("/session/status", {}, token)[0], 401)
        self.assertEqual(self.post("/pair/check", {"request": pending})[1]["status"], "expired")

    def test_decline_and_cancel_never_return_a_token(self):
        declined = self.request_id()
        self.pairing.decide(declined, False)
        self.assertEqual(self.post("/pair/check", {"request": declined}), (200, {"status": "declined"}))
        cancelled = self.request_id()
        self.post("/pair/cancel", {"request": cancelled})
        self.pairing.decide(cancelled, True)
        self.assertEqual(self.post("/pair/check", {"request": cancelled}), (200, {"status": "expired"}))

    def test_phone_can_end_approved_session(self):
        token = self.approve(self.request_id())
        self.assertEqual(self.post("/session/disconnect", {}, token), (200, {"status": "disconnected"}))
        self.assertEqual(self.post("/session/status", {}, token)[0], 401)
        self.assertIsNone(self.pairing.snapshot()["connected"])

    def test_idle_and_code_expiry(self):
        self.now += CODE_LIFETIME
        self.assertEqual(self.request()[0], 410)
        self.pairing.refresh()
        token = self.approve(self.request_id())
        self.now += SESSION_LIFETIME - 1
        self.assertEqual(self.post("/session/status", {}, token)[0], 200)
        self.now += SESSION_LIFETIME
        self.assertEqual(self.post("/session/status", {}, token)[0], 401)

    def test_incorrect_code_locks_pairing_until_refresh(self):
        code = self.pairing.snapshot()["code"]
        wrong = f"{(int(code) + 1) % 1_000_000:06d}"
        for _ in range(MAX_INCORRECT_CODES):
            self.assertEqual(self.request(wrong)[0], 403)
        self.assertEqual(self.request(code)[0], 410)
        self.pairing.refresh()
        self.assertEqual(self.request()[0], 200)

    def test_untrusted_certificate_stops_pair_request(self):
        with self.assertRaises(OSError):
            self.post("/pair/request", {"code": self.pairing.snapshot()["code"], "device": "Android"},
                      trust=ssl.create_default_context())
        self.assertIsNone(self.pairing.snapshot()["pending"])

    def test_screen_requires_current_phone_and_local_share(self):
        request_id = self.request_id()
        token = self.approve(request_id)
        self.assertEqual(self.post("/screen/frame", {}, token), (200, {"sharing": False}))
        key = self.pairing.start_screen(request_id)
        frame = base64.b64encode(b"\xff\xd8test-frame\xff\xd9").decode()
        self.pairing.publish_screen(key, frame)
        self.assertEqual(self.post("/screen/frame", {}, "wrong-token")[0], 401)
        status, reply = self.post("/screen/frame", {}, token)
        self.assertEqual(status, 200)
        self.assertEqual(reply["frame"], frame)
        self.assertNotIn("frame", self.post("/screen/frame", {"after": reply["sequence"]}, token)[1])
        self.now += 5
        self.assertEqual(self.post("/screen/frame", {}, token), (200, {"sharing": False}))
        self.pairing.stop_screen(key)
        self.assertEqual(self.post("/screen/frame", {}, token), (200, {"sharing": False}))
        self.post("/session/disconnect", {}, token)
        self.assertEqual(self.post("/screen/frame", {}, token)[0], 401)


if __name__ == "__main__":
    unittest.main()
