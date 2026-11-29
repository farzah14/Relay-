import base64
import json
import socket
import ssl
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

from live_stream import (
    H264_CHUNK, H264_HEADER, H264_QUEUE_MAX, HEADER, INITIAL_FRAME_BYTES,
    MIN_FRAME_BYTES, MIN_FRAME_INTERVAL, UPGRADE, VIDEO_ACK_BUDGET,
    VIDEO_WINDOW, LiveStream, json_packet, packet,
)
from remote_input import HOLD_SECONDS, InputError, InvalidInput
from server import CODE_LIFETIME, MAX_INCORRECT_CODES, SESSION_LIFETIME, Pairing, PairingServer, make_identity
from wayland_input import WaylandInput
from x11_input import SHIFT, X11Input


class TestInputBackend:
    platform = "Wayland"
    pointer = True
    keyboard = True
    text_mode = "keys"

    def __init__(self):
        self.events = []
        self.closed = False

    def open(self):
        pass

    def close(self):
        self.closed = True

    def button(self, name, pressed):
        self.events.append(("button", name, pressed))

    def move(self, dx, dy):
        self.events.append(("move", dx, dy))

    def validate_text(self, text):
        if not text.isascii():
            raise InvalidInput("Unsupported character.")


class DenyingBackend(TestInputBackend):
    def open(self):
        raise InputError("Desktop permission was declined.")

class MonitorBackend(TestInputBackend):
    platform = "X11"
    monitor = (1, 0, 0, 1024, 768)

    def screen_bounds(self, width, height):
        return self.monitor if (width, height) == (1024, 768) else None

    def point(self, bounds, x, y):
        self.events.append(("point", bounds, x, y))

    def click(self, button):
        self.events.append(("click", button))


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
        self.pairing = Pairing(lambda: self.now, TestInputBackend)
        self.server = PairingServer("127.0.0.1", 0, self.context, self.pairing)
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True,
        )
        self.thread.start()
        self.addCleanup(self.pairing.disconnect)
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

    def live_screen(self, request):
        key = self.pairing.start_screen(request)
        self.pairing.publish_screen(key, base64.b64encode(b"\xff\xd8frame\xff\xd9").decode())
        return key

    def wait_for_controls(self, state, token):
        for _ in range(100):
            _, reply = self.post("/screen/frame", {"input": 1}, token)
            if reply["input"]["state"] == state:
                return reply["input"]
        self.fail(f"Input did not enter state {state}.")

    def test_input_needs_phone_token_active_share_and_fresh_desktop_grant(self):
        request = self.request_id()
        token = self.approve(request)
        share = self.live_screen(request)
        event = {"type": "move", "dx": 4, "dy": -9}
        self.assertEqual(self.post("/input/events", {"actions": [event]})[0], 401)
        self.assertEqual(self.post("/input/events", {"actions": [event]}, token)[0], 403)
        self.assertNotIn("input", self.post("/screen/frame", {}, token)[1])
        self.assertFalse(self.pairing.snapshot()["input_client"])
        self.post("/screen/frame", {"input": 1}, token)

        self.pairing.set_input(share, True)
        grant = self.wait_for_controls("enabled", token)["key"]
        backend = self.pairing.session.input_grant.backend
        self.assertNotIn("key", self.pairing.snapshot()["input"])
        self.assertEqual(self.post("/input/events", {"key": grant, "actions": [event]}, "other")[0], 401)
        self.assertEqual(self.post("/input/events", {"key": grant, "actions": [event]}, token)[0], 200)
        self.assertEqual(backend.events, [("move", 4, -9)])
        invalid = [event, {"type": "text", "text": "é"}]
        self.assertEqual(self.post("/input/events", {"key": grant, "actions": invalid}, token)[0], 400)
        self.assertEqual(len(backend.events), 1)

        self.pairing.set_input(share, False)
        self.assertTrue(backend.closed)
        self.assertTrue(self.post("/screen/frame", {}, token)[1]["sharing"])
        self.pairing.set_input(share, True)
        self.assertNotEqual(grant, self.wait_for_controls("enabled", token)["key"])
        self.assertEqual(self.post("/input/events", {"key": grant, "actions": [event]}, token)[0], 403)

    def test_drag_releases_on_idle_stop_and_disconnect(self):
        request = self.request_id()
        token = self.approve(request)
        share = self.live_screen(request)
        self.post("/screen/frame", {"input": 1}, token)
        self.pairing.set_input(share, True)
        grant = self.wait_for_controls("enabled", token)["key"]
        backend = self.pairing.session.input_grant.backend

        def start_drag():
            data = {"key": grant, "actions": [{"type": "drag-start"}]}
            self.assertEqual(self.post("/input/events", data, token)[0], 200)

        start_drag()
        self.now += HOLD_SECONDS
        self.pairing.tick()
        self.assertEqual(backend.events[-1], ("button", "left", False))
        start_drag()
        self.pairing.stop_screen(share)
        self.assertEqual(backend.events, [("button", "left", True), ("button", "left", False)] * 2)

        share = self.live_screen(request)
        self.pairing.set_input(share, True)
        grant = self.wait_for_controls("enabled", token)["key"]
        backend = self.pairing.session.input_grant.backend
        start_drag()
        self.post("/session/disconnect", {}, token)
        self.assertEqual(backend.events, [("button", "left", True), ("button", "left", False)])
        self.assertTrue(backend.closed)

    def test_denied_wayland_permission_keeps_live_view(self):
        self.pairing.input_backend = DenyingBackend
        request = self.request_id()
        token = self.approve(request)
        share = self.live_screen(request)
        self.post("/screen/frame", {"input": 1}, token)
        self.pairing.set_input(share, True)
        denied = self.wait_for_controls("failed", token)
        self.assertIn("declined", denied["message"])
        self.assertNotIn("key", denied)
        self.assertTrue(self.post("/screen/frame", {}, token)[1]["sharing"])

    def stream(self, token, expected=101, codecs=None):
        raw = socket.create_connection(("127.0.0.1", self.server.server_port), timeout=2)
        connection = self.trust.wrap_socket(raw, server_hostname="127.0.0.1")
        reader = connection.makefile("rb")
        self.addCleanup(connection.close)
        self.addCleanup(reader.close)
        codec_header = f"X-Relay-Codecs: {codecs}\r\n" if codecs else ""
        request = (
            "POST /session/stream HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: Upgrade\r\n"
            f"Upgrade: {UPGRADE}\r\n{codec_header}Authorization: Bearer {token}\r\nContent-Length: 0\r\n\r\n"
        )
        connection.sendall(request.encode())
        self.assertEqual(int(reader.readline().split()[1]), expected)
        while reader.readline() not in (b"\r\n", b""):
            pass
        return connection, reader

    def read_message(self, reader):
        kind, length = HEADER.unpack(reader.read(HEADER.size))
        payload = reader.read(length)
        self.assertEqual(len(payload), length)
        return kind, payload

    def read_until(self, reader, expected, predicate=lambda _: True):
        while True:
            kind, body = self.read_message(reader)
            if kind == expected and predicate(body):
                return body

    def test_live_stream_gates_input_and_only_sends_latest_frame_when_slow(self):
        request = self.request_id()
        token = self.approve(request)
        self.stream("bad-token", 401)
        connection, reader = self.stream(token)
        self.stream(token, 409)
        self.assertFalse(json.loads(self.read_until(reader, b"S"))["sharing"])
        connection.sendall(json_packet(b"I", {"actions": [{"type": "drag-start"}]}))
        self.assertEqual(json.loads(self.read_until(reader, b"A"))["status"], 403)
        share = self.live_screen(request)
        self.assertTrue(json.loads(self.read_until(reader, b"S"))["sharing"])
        self.assertEqual(self.read_until(reader, b"F"), b"\xff\xd8frame\xff\xd9")
        self.pairing.set_input(share, True)
        status = json.loads(self.read_until(reader, b"S", lambda body: json.loads(body)["input"]["state"] == "enabled"))
        grant = status["input"]["key"]
        backend = self.pairing.session.input_grant.backend

        # Fill the window without ACKs. Input can still be processed and only
        # the newest pending capture will be sent when the first ACK arrives.
        for index in range(1, VIDEO_WINDOW):
            jpeg = b"\xff\xd8in-flight-" + str(index).encode() + b"\xff\xd9"
            self.pairing.publish_screen(share, base64.b64encode(jpeg).decode())
            self.assertEqual(self.read_until(reader, b"F"), jpeg)
        for suffix in (b"discarded", b"newest"):
            self.pairing.publish_screen(share, base64.b64encode(b"\xff\xd8" + suffix + b"\xff\xd9").decode())
        connection.sendall(json_packet(b"I", {"key": grant, "actions": [{"type": "drag-start"}]}))
        kind, reply = self.read_message(reader)
        self.assertEqual((kind, json.loads(reply)["status"]), (b"A", 200))
        self.assertEqual(backend.events, [("button", "left", True)])
        connection.sendall(packet(b"F", b""))
        self.assertEqual(self.read_until(reader, b"F"), b"\xff\xd8newest\xff\xd9")

        connection.sendall(packet(b"P", b"\x00"))
        self.read_until(reader, b"P")
        self.assertEqual(backend.events[-1], ("button", "left", False))
        connection.sendall(json_packet(b"I", {"key": grant, "actions": [{"type": "drag-start"}]}))
        self.assertEqual(json.loads(self.read_until(reader, b"A"))["status"], 403)
        connection.sendall(packet(b"P", b"\x01") + packet(b"F", b"") * VIDEO_WINDOW)
        self.read_until(reader, b"P")
        actions = [{"type": "move", "dx": 4, "dy": 1}, {"type": "drag-start"}]
        connection.sendall(json_packet(b"I", {"key": grant, "actions": actions}))
        self.assertEqual(json.loads(self.read_until(reader, b"A"))["status"], 200)
        self.assertEqual(backend.events[-2:], [("move", 4, 1), ("button", "left", True)])
        reader.close()
        connection.close()
        deadline = time.monotonic() + 2
        while self.pairing.snapshot()["connected"] and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertIsNone(self.pairing.snapshot()["connected"])
        self.assertEqual(backend.events[-1], ("button", "left", False))

    def test_live_stream_splits_larger_frames_and_revokes_control_on_stop(self):
        request = self.request_id()
        token = self.approve(request)
        share = self.live_screen(request)
        jpeg = b"\xff\xd8" + bytes(range(256)) * 72 + b"\xff\xd9"
        self.pairing.publish_screen(share, base64.b64encode(jpeg).decode())
        connection, reader = self.stream(token)
        self.read_until(reader, b"S")
        chunks = []
        while True:
            kind, payload = self.read_message(reader)
            self.assertIn(kind, (b"V", b"F"))
            self.assertLessEqual(len(payload), 4096)
            chunks.append(payload)
            if kind == b"F":
                break
        self.assertGreater(len(chunks), 1)
        self.assertEqual(b"".join(chunks), jpeg)
        connection.sendall(packet(b"F", b""))

        self.pairing.set_input(share, True)
        status = json.loads(self.read_until(reader, b"S", lambda body: json.loads(body)["input"]["state"] == "enabled"))
        grant = status["input"]["key"]
        connection.sendall(json_packet(b"I", {"key": grant, "actions": [{"type": "drag-start"}]}))
        self.assertEqual(json.loads(self.read_until(reader, b"A"))["status"], 200)
        backend = self.pairing.session.input_grant.backend
        self.pairing.stop_screen(share)
        self.assertFalse(json.loads(self.read_until(reader, b"S"))["sharing"])
        self.assertTrue(backend.closed)
        self.assertEqual(backend.events[-1], ("button", "left", False))

    def test_video_window_limits_bytes_and_recovers_after_delayed_ack(self):
        request = self.request_id()
        token = self.approve(request)
        share = self.live_screen(request)
        stream = LiveStream(None, self.pairing, token, None)
        self.pairing.open_stream(stream)
        self.assertEqual(stream.next_packet()[:1], b"S")
        jpeg = base64.b64encode(b"\xff\xd8" + b"x" * 63_996 + b"\xff\xd9").decode()
        self.pairing.publish_screen(share, jpeg)
        while stream.next_packet()[:1] == b"V":
            pass
        self.assertEqual(stream.video_pending_bytes, 64_000)

        self.pairing.publish_screen(share, jpeg)
        self.assertEqual(stream.next_packet(), b"")
        stream.video_sent[0] = (time.monotonic() - 1, 64_000)
        stream.receive(packet(b"F", b""))
        self.assertGreater(stream.frame_interval, MIN_FRAME_INTERVAL)
        while stream.next_packet()[:1] == b"V":
            pass
        self.assertEqual(stream.video_pending_bytes, 64_000)
        stream.receive(packet(b"F", b""))
        self.assertEqual(stream.frame_interval, MIN_FRAME_INTERVAL)

    def test_stale_video_ack_reduces_capture_size_and_blocks_pipelining(self):
        request = self.request_id()
        token = self.approve(request)
        share = self.live_screen(request)
        stream = LiveStream(None, self.pairing, token, None)
        self.pairing.open_stream(stream)
        self.assertEqual(stream.next_packet()[:1], b"S")

        first = b"\xff\xd8" + b"a" * (INITIAL_FRAME_BYTES - 4) + b"\xff\xd9"
        latest = b"\xff\xd8latest\xff\xd9"
        response = self.pairing.publish_screen(share, base64.b64encode(first).decode())
        self.assertEqual(response["maxFrameBytes"], INITIAL_FRAME_BYTES)
        while stream.next_packet()[:1] == b"V":
            pass
        stream.video_sent[0] = (time.monotonic() - VIDEO_ACK_BUDGET * 5, len(first))
        self.pairing.publish_screen(share, base64.b64encode(latest).decode())
        self.assertEqual(stream.next_packet(), b"")

        stream.receive(packet(b"F", b""))
        self.assertEqual(stream.next_packet(), packet(b"F", latest))
        self.assertEqual(stream.frame_byte_limit, MIN_FRAME_BYTES)
        stream.receive(packet(b"F", b""))
        response = self.pairing.publish_screen(share, base64.b64encode(latest).decode())
        self.assertGreater(response["maxFrameBytes"], MIN_FRAME_BYTES)

    def test_direct_pointer_requires_verified_monitor_and_releases_on_monitor_change(self):
        self.pairing.input_backend = MonitorBackend
        request = self.request_id()
        token = self.approve(request)
        share = self.live_screen(request)
        frame = base64.b64encode(b"\xff\xd8frame\xff\xd9").decode()
        dimensions = {"width": 1024, "height": 768}
        self.pairing.publish_screen(share, frame, {"surface": "window", **dimensions})
        self.post("/screen/frame", {"input": 1}, token)
        self.pairing.set_input(share, True)
        grant = self.wait_for_controls("enabled", token)
        backend = self.pairing.session.input_grant.backend
        tap = {"type": "tap-point", "x": 2500, "y": 7500}

        def send(*actions):
            return self.post("/input/events", {"key": grant["key"], "actions": actions}, token)[0]

        self.assertFalse(grant["absolute"])
        self.assertEqual(send(tap), 400)
        self.assertEqual(backend.events, [])
        self.pairing.publish_screen(share, frame, {"surface": "monitor", **dimensions})
        self.assertTrue(self.wait_for_controls("enabled", token)["absolute"])
        self.assertEqual(send({**tap, "x": 10001}), 400)
        self.assertEqual(send(tap), 200)
        self.assertEqual(backend.events, [
            ("point", backend.monitor, 2500, 7500), ("click", "left"),
        ])
        self.assertEqual(send({"type": "drag-start"}), 200)
        backend.monitor = (2, 0, 0, 1024, 768)
        self.assertEqual(send(tap), 400)
        self.assertEqual(backend.events[-1], ("button", "left", False))
        self.assertFalse(self.wait_for_controls("enabled", token)["absolute"])

    def test_h264_stream_negotiation_gop_safety_and_jpeg_fallback(self):
        request = self.request_id()
        token = self.approve(request)
        connection, reader = self.stream(token, codecs="h264,jpeg")
        self.assertFalse(json.loads(self.read_until(reader, b"S"))["sharing"])
        share = self.pairing.start_screen(request)
        self.assertEqual(self.pairing.screen_codec(), "h264")

        # Delta frame before any IDR must be dropped cleanly; keyframe starts stream.
        delta = b"\x00\x00\x00\x01\x41delta"
        idr = b"\x00\x00\x00\x01\x65" + (b"k" * (H264_CHUNK + 200))
        res = self.pairing.publish_screen_binary(share, delta, "video/h264", frame_size=(1280, 720), keyframe=False)
        self.assertTrue(res["keyframe"])
        res = self.pairing.publish_screen_binary(share, idr, "video/h264", frame_size=(1280, 720), keyframe=True)
        self.assertEqual(res["codec"], "h264")
        self.assertFalse(res["keyframe"])
        self.assertTrue(json.loads(self.read_until(reader, b"S"))["sharing"])

        chunks = []
        while True:
            kind, payload = self.read_message(reader)
            self.assertIn(kind, (b"H", b"E"))
            chunks.append(payload)
            if kind == b"E":
                break
        assembled = b"".join(chunks)
        flags, width, height = H264_HEADER.unpack_from(assembled)
        self.assertEqual((flags, width, height), (1, 1280, 720))
        self.assertEqual(assembled[H264_HEADER.size:], idr)
        connection.sendall(packet(b"F", b""))

        # Requesting a keyframe via 'R' sets keyframe=True on next upload response.
        connection.sendall(packet(b"R", b""))
        deadline = time.monotonic() + 2
        while not self.pairing.session.stream.keyframe_requested and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(
            self.pairing.publish_screen_binary(share, b"", "application/octet-stream")["keyframe"]
        )

        # Runtime fallback via 'C\x00' switches codec to JPEG and delivers JPEG frames.
        connection.sendall(packet(b"C", b"\x00"))
        deadline = time.monotonic() + 2
        while self.pairing.screen_codec() != "jpeg" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.pairing.screen_codec(), "jpeg")
        jpeg = b"\xff\xd8fallback-jpeg\xff\xd9"
        self.pairing.publish_screen_binary(share, jpeg, "image/jpeg")
        self.assertEqual(self.read_until(reader, b"F"), jpeg)

    def test_browser_jpeg_fallback_streams_to_h264_capable_phone(self):
        request = self.request_id()
        token = self.approve(request)
        _, reader = self.stream(token, codecs="h264,jpeg")
        self.assertFalse(json.loads(self.read_until(reader, b"S"))["sharing"])
        share = self.pairing.start_screen(request)
        self.assertEqual(self.pairing.screen_codec(), "h264")
        # Browser without WebCodecs H.264 uploads JPEG -> companion auto-switches to JPEG.
        jpeg = b"\xff\xd8browser-jpeg\xff\xd9"
        res = self.pairing.publish_screen_binary(share, jpeg, "image/jpeg")
        self.assertEqual(res["codec"], "jpeg")
        self.assertTrue(json.loads(self.read_until(reader, b"S"))["sharing"])
        self.assertEqual(self.read_until(reader, b"F"), jpeg)

    def test_h264_queue_overflow_requests_keyframe_instead_of_dropping_mid_gop(self):
        request = self.request_id()
        token = self.approve(request)
        share = self.pairing.start_screen(request)
        stream = LiveStream(None, self.pairing, token, None, supports_h264=True)
        self.pairing.open_stream(stream)
        self.assertTrue(stream.consume_keyframe_request())
        stream.enqueue_h264(True, 640, 360, b"\x00\x00\x00\x01\x65idr")
        for idx in range(H264_QUEUE_MAX):
            stream.enqueue_h264(False, 640, 360, f"p{idx}".encode())
        # Exceeding H264_QUEUE_MAX clears backlog and demands a clean IDR.
        self.assertEqual(len(stream.h264_queue), 0)
        self.assertTrue(stream.waiting_for_keyframe)
        self.assertTrue(stream.consume_keyframe_request())
        # Subsequent P-frame is ignored until an IDR arrives.
        stream.enqueue_h264(False, 640, 360, b"stale-p")
        self.assertEqual(len(stream.h264_queue), 0)

    def test_live_stream_wakes_immediately_on_notify(self):
        request = self.request_id()
        token = self.approve(request)
        share = self.pairing.start_screen(request)
        _, reader = self.stream(token, codecs="h264,jpeg")
        self.assertFalse(json.loads(self.read_until(reader, b"S"))["sharing"])
        # Wait briefly so LiveStream.run() is parked in select() (POLL_SECONDS=0.200).
        time.sleep(0.05)
        start = time.monotonic()
        self.pairing.publish_screen_binary(
            share, b"\x00\x00\x00\x01\x65idr", "video/h264", frame_size=(640, 360), keyframe=True,
        )
        self.assertTrue(json.loads(self.read_until(reader, b"S"))["sharing"])
        self.assertEqual(self.read_until(reader, b"E")[H264_HEADER.size:], b"\x00\x00\x00\x01\x65idr")
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 0.12)

    def test_realtime_ascii_uses_direct_keys_and_unicode_uses_clipboard(self):
        # Wayland: ASCII in clipboard mode uses sequential NotifyKeyboardKeysym, not Ctrl+V.
        wayland = WaylandInput()
        wayland.text_mode = "clipboard"
        sent = []
        wayland._send = lambda commands, selection=None: sent.append((commands, selection))
        wayland.text("Hi\n")
        self.assertEqual(len(sent), 1)
        commands, selection = sent[0]
        self.assertIsNone(selection)
        self.assertEqual([cmd[2] for cmd in commands], [
            (ord("H"), 1), (ord("H"), 0),
            (ord("i"), 1), (ord("i"), 0),
            (0xff0d, 1), (0xff0d, 0),
        ])

        sent.clear()
        wayland.text("Halo 😀")
        self.assertEqual(len(sent), 1)
        commands, selection = sent[0]
        self.assertEqual(selection, "Halo 😀".encode())
        self.assertEqual(len(commands), 4)

        # X11: ASCII types via XTest keycodes (holding Shift for uppercase).
        class FakeConnection:
            def __init__(self):
                self.mapping = {
                    ord("a"): [(38, 0)],
                    ord("A"): [(38, 1)],
                    0xff0d: [(36, 0)],
                }

            def keysym_to_keycodes(self, symbol):
                return self.mapping.get(symbol, [])

            def keysym_to_keycode(self, symbol):
                if symbol == SHIFT:
                    return 50
                codes = self.mapping.get(symbol, [])
                return codes[0][0] if codes else 0

        x11 = X11Input()
        x11.connection = FakeConnection()
        events = []
        x11.fake = lambda event_type, detail=0, **options: events.append((event_type, detail))
        x11.text("Aa\n")
        self.assertEqual([detail for _, detail in events], [50, 38, 38, 50, 38, 38, 36, 36])


if __name__ == "__main__":
    unittest.main()
