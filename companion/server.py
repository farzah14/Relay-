import base64
import binascii
import hashlib
import ipaddress
import json
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from live_stream import LiveStream, UPGRADE
from remote_input import INPUT_VERSION, InputError, InputGrant, InvalidInput, parse_actions


CODE_LIFETIME = 300
APPROVAL_LIFETIME = 90
SESSION_LIFETIME = 45
SCREEN_LIFETIME = 4
MAX_INCORRECT_CODES = 8
LAN_RANGES = tuple(ipaddress.ip_network(network) for network in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
))


def private_address(value):
    address = ipaddress.IPv4Address(value)
    if not any(address in network for network in LAN_RANGES):
        raise ValueError("Use the private IPv4 address of your Wi-Fi connection.")
    return str(address)


def default_address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect(("1.1.1.1", 53))
        return private_address(route.getsockname()[0])


@dataclass
class Approval:
    request_id: str
    device: str
    peer: str
    expires: float
    status: str = "pending"


@dataclass
class Session:
    token: str
    request_id: str
    device: str
    expires: float
    screen_key: str = ""
    screen_frame: bytes = b""
    screen_sequence: int = 0
    screen_time: float = 0
    screen_live: bool = False
    screen_capture: tuple = None
    screen_bounds: tuple = None
    input_client: bool = False
    input_grant: InputGrant = None
    stream: LiveStream = None


class Rejected(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message
        super().__init__(message)


class Pairing:
    def __init__(self, clock=time.monotonic, input_backend=None, input_issue=None):
        self.clock = clock
        self.input_backend = input_backend
        self.input_issue = input_issue
        self.lock = threading.Lock()
        self.approval = None
        self.session = None
        self._new_code()

    def _new_code(self):
        self.code = f"{secrets.randbelow(1_000_000):06d}"
        self.code_expires = self.clock() + CODE_LIFETIME
        self.incorrect = 0

    def _expire(self):
        now = self.clock()
        if self.approval and self.approval.expires <= now:
            was_pending = self.approval.status == "pending"
            self.approval = None
            if was_pending:
                self._new_code()
        if self.session and self.session.expires <= now:
            self._end_session()
        if self.session and self.session.input_grant:
            grant = self.session.input_grant
            if not self._live_screen(self.session, now):
                self._disable_input()
            elif grant.state == "enabled" and grant.backend.closed:
                self._fail_input(grant, "Desktop permission ended. Enable controls to reconnect.")
            elif grant.held_until is not None and now >= grant.held_until:
                try:
                    grant.release()
                except InputError as error:
                    self._fail_input(grant, str(error))

    def tick(self):
        with self.lock:
            self._expire()

    def snapshot(self):
        with self.lock:
            self._expire()
            pending = self.approval and self.approval.status == "pending"
            return {
                "code": self.code,
                "seconds": max(0, int(self.code_expires - self.clock())),
                "locked": self.incorrect >= MAX_INCORRECT_CODES,
                "pending": (self.approval.request_id, self.approval.device, self.approval.peer) if pending else None,
                "connected": self.session.device if self.session else None,
                "session_id": self.session.request_id if self.session else None,
                "sharing": bool(self.session and self.session.screen_key),
                "rtc_client": bool(self.session and self.session.stream and self.session.stream.supports_rtc),
                "input_client": bool(self.session and self.session.input_client),
                "input_ready": bool(self.session and self._live_screen(self.session, self.clock())),
                "input": self._input_status(self.session),
            }

    def refresh(self):
        with self.lock:
            self._expire()
            if not self.session and (not self.approval or self.approval.status != "pending"):
                self._new_code()

    def request(self, code, device, peer):
        if (not isinstance(code, str) or len(code) != 6 or not code.isascii()
                or not code.isdecimal()):
            raise Rejected(400, "Enter the six-digit code shown on the computer.")
        with self.lock:
            self._check_available()
            if self.incorrect >= MAX_INCORRECT_CODES or self.clock() >= self.code_expires:
                raise Rejected(410, "Get a new pairing code on the computer.")
            if not secrets.compare_digest(code, self.code):
                self.incorrect += 1
                raise Rejected(403, "The pairing code does not match.")
            return self._start_approval(device, peer)

    def request_internet(self, device):
        with self.lock:
            self._check_available()
            return self._start_approval(device, "Over the internet")

    def _check_available(self):
        self._expire()
        if self.session or (self.approval and self.approval.status == "pending"):
            raise Rejected(409, "The computer is already pairing or connected.")

    def _start_approval(self, device, peer):
        if not isinstance(device, str):
            raise Rejected(400, "A phone name is required.")
        device = "".join(character for character in device if character.isprintable()).strip()[:50]
        request_id = secrets.token_urlsafe(24)
        self.approval = Approval(request_id, device or "Android phone", peer, self.clock() + APPROVAL_LIFETIME)
        self.code_expires = self.clock()
        return request_id

    def decide(self, request_id, allow):
        with self.lock:
            self._expire()
            if not self.approval or self.approval.request_id != request_id or self.approval.status != "pending":
                return
            if allow:
                self.approval.status = "approved"
                self.session = Session(
                    secrets.token_urlsafe(32), request_id, self.approval.device, self.clock() + SESSION_LIFETIME,
                )
            else:
                self.approval.status = "declined"
                self._new_code()

    def check(self, request_id):
        with self.lock:
            self._expire()
            if self.session and self._matches(self.session.request_id, request_id):
                return {"status": "approved", "token": self.session.token, "computer": socket.gethostname(),
                        "stream": 1}
            if self.approval and self._matches(self.approval.request_id, request_id):
                return {"status": self.approval.status if self.approval.status != "approved" else "expired"}
            return {"status": "expired"}

    def cancel(self, request_id):
        with self.lock:
            self._expire()
            matches_session = self.session and self._matches(self.session.request_id, request_id)
            matches_approval = self.approval and self._matches(self.approval.request_id, request_id)
            if matches_session or matches_approval:
                self._end_session()

    def disconnect(self):
        with self.lock:
            self._end_session()

    def _end_session(self):
        if self.session and self.session.stream:
            self.session.stream.rtc.clear()
        self._disable_input()
        self.session = None
        self.approval = None
        self._new_code()

    def session_action(self, token, disconnect=False, request_scope=None):
        with self.lock:
            self._authorized_session(token, request_scope)
            if disconnect:
                self._end_session()
            else:
                self.session.expires = self.clock() + SESSION_LIFETIME

    def _authorized_session(self, token, request_scope):
        self._expire()
        if (not self.session or not self._matches(self.session.token, token)
                or request_scope is not None and self.session.request_id != request_scope):
            raise Rejected(401, "The computer ended the session.")
        return self.session

    def start_screen(self, session_id):
        with self.lock:
            self._expire()
            if not self.session or not self._matches(self.session.request_id, session_id):
                raise Rejected(409, "Pair your phone before sharing a screen.")
            self._disable_input()
            if self.session.stream:
                self.session.stream.rtc.clear()
            self.session.screen_key = secrets.token_urlsafe(24)
            self.session.screen_frame = b""
            self.session.screen_live = False
            self.session.screen_capture = self.session.screen_bounds = None
            return self.session.screen_key

    def screen_codec(self):
        with self.lock:
            stream = self.session.stream if self.session else None
            return stream.codec if stream else "jpeg"

    def stop_screen(self, key):
        with self.lock:
            self._expire()
            if self.session and self.session.screen_key and self._matches(self.session.screen_key, key):
                self._disable_input()
                if self.session.stream:
                    self.session.stream.rtc.clear()
                self.session.screen_key = ""
                self.session.screen_frame = b""
                self.session.screen_live = False
                self.session.screen_capture = self.session.screen_bounds = None
                self._notify_stream()

    def publish_screen(self, key, frame, source=None):
        if not isinstance(frame, str) or len(frame) > 94_000:
            raise Rejected(400, "The screen frame is too large.")
        try:
            data = base64.b64decode(frame, validate=True)
        except (ValueError, binascii.Error) as error:
            raise Rejected(400, "The screen frame is invalid.") from error
        return self.publish_screen_binary(key, data, "image/jpeg", source)

    def publish_screen_binary(self, key, data, mime, source=None, frame_size=None, keyframe=False):
        if not isinstance(data, (bytes, bytearray)):
            raise Rejected(400, "The screen frame is invalid.")
        data = bytes(data)
        if mime == "image/jpeg":
            if len(data) > 70_500:
                raise Rejected(400, "The screen frame is too large.")
            if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
                raise Rejected(400, "The screen frame is invalid.")
        elif mime == "video/h264":
            if not 0 < len(data) <= 256_000:
                raise Rejected(400, "The screen frame is too large.")
            if (not isinstance(frame_size, tuple) or len(frame_size) != 2
                    or not all(type(size) is int and 0 < size <= 32768 for size in frame_size)):
                raise Rejected(400, "The screen frame size is invalid.")
        elif mime == "application/octet-stream":
            if data:
                raise Rejected(400, "The screen heartbeat must be empty.")
        else:
            raise Rejected(415, "Unsupported screen frame format.")
        capture = None
        if isinstance(source, dict) and source.get("surface") == "monitor":
            width, height = source.get("width"), source.get("height")
            if all(type(size) is int and 0 < size <= 32768 for size in (width, height)):
                capture = (width, height)
        with self.lock:
            self._expire()
            if not self.session or not self.session.screen_key or not self._matches(self.session.screen_key, key):
                raise Rejected(409, "Screen sharing ended.")
            session = self.session
            if session.screen_capture != capture:
                if session.screen_bounds and session.input_grant:
                    try:
                        session.input_grant.release()
                    except InputError as error:
                        self._fail_input(session.input_grant, str(error))
                session.screen_capture = capture
                session.screen_bounds = self._screen_bounds(session)
            now = self.clock()
            if mime == "image/jpeg":
                session.screen_frame = data
                session.screen_sequence += 1
                session.screen_live = True
                session.screen_time = now
            elif mime == "video/h264":
                session.screen_sequence += 1
                session.screen_live = True
                session.screen_time = now
            elif session.screen_live:
                session.screen_time = now
            stream = session.stream
            if stream:
                if mime == "video/h264":
                    stream.enqueue_h264(bool(keyframe), frame_size[0], frame_size[1], data)
                elif mime == "image/jpeg":
                    if stream.codec != "jpeg":
                        stream.codec = "jpeg"
                        stream._clear_h264(request_keyframe=False)
                        stream.last_sequence = -1
                    stream.notify()
            streaming = bool(stream and stream.foreground)
            response = {
                "interval": stream.frame_interval if streaming else 400,
                "streaming": streaming,
                "codec": stream.codec if stream else "jpeg",
            }
            if streaming:
                response["maxFrameBytes"] = stream.frame_byte_limit
                if stream.codec == "h264":
                    response["bitrate"] = stream.target_bitrate
                    response["keyframe"] = stream.consume_keyframe_request()
            return response

    def _notify_stream(self):
        if self.session and self.session.stream:
            self.session.stream.notify()

    @staticmethod
    def _live_screen(session, now):
        return bool(session.screen_key and session.screen_live and now - session.screen_time <= SCREEN_LIFETIME)

    def screen(self, token, request_scope, after, input_version=None):
        with self.lock:
            session = self._authorized_session(token, request_scope)
            now = self.clock()
            session.expires = now + SESSION_LIFETIME
            live = self._live_screen(session, now)
            result = {"sharing": live}
            if live:
                result["sequence"] = session.screen_sequence
                if session.screen_sequence != after:
                    result["frame"] = base64.b64encode(session.screen_frame).decode("ascii")
            if type(input_version) is int and input_version == INPUT_VERSION:
                session.input_client = True
                result["input"] = self._input_status(session, phone=True)
            return result

    def open_stream(self, stream):
        with self.lock:
            session = self._authorized_session(stream.token, stream.scope)
            if session.stream:
                raise Rejected(409, "The paired phone is already streaming.")
            session.input_client = True
            session.stream = stream
            session.expires = self.clock() + SESSION_LIFETIME

    def _stream_session(self, stream):
        session = self._authorized_session(stream.token, stream.scope)
        if session.stream is not stream:
            raise Rejected(401, "The computer ended the session.")
        return session

    def stream_screen(self, stream):
        with self.lock:
            session = self._stream_session(stream)
            live = self._live_screen(session, self.clock())
            status = {"sharing": live, "input": self._input_status(session, phone=True)}
            return status, session.screen_sequence, session.screen_frame if live else b""

    def stream_visibility(self, stream, visible):
        with self.lock:
            session = self._stream_session(stream)
            if visible:
                session.expires = self.clock() + SESSION_LIFETIME
            elif session.input_grant:
                try:
                    session.input_grant.release()
                except InputError as error:
                    self._fail_input(session.input_grant, str(error))

    def stream_frame_interval(self, stream, interval):
        with self.lock:
            self._stream_session(stream)
            stream.frame_interval = interval

    def stream_input(self, stream, payload):
        try:
            body = json.loads(payload)
            if not isinstance(body, dict):
                raise ValueError()
        except (ValueError, RecursionError):
            return {"status": 400, "error": "Invalid input message."}
        with self.lock:
            self._stream_session(stream)
            if not stream.foreground:
                return {"status": 403, "error": "Open Relay to use controls."}
            try:
                self._apply_input(self.session, body)
            except Rejected as error:
                return {"status": error.status, "error": error.message}
            return {"status": 200}

    def close_stream(self, stream):
        with self.lock:
            if self.session and self.session.stream is stream:
                self._end_session()

    def _input_status(self, session, phone=False):
        if session and session.input_grant:
            status = session.input_grant.status(phone)
            status["absolute"] = bool(session.screen_bounds and status["pointer"])
            return status
        if not self.input_backend:
            return {
                "state": "unavailable",
                "message": self.input_issue or "This desktop session does not support Relay controls.",
            }
        return {"state": "disabled", "platform": self.input_backend.platform}

    @staticmethod
    def _screen_bounds(session):
        grant = session.input_grant
        if session.screen_capture and grant and grant.state == "enabled" and grant.backend.pointer:
            bounds = getattr(grant.backend, "screen_bounds", None)
            if bounds:
                return bounds(*session.screen_capture)
        return None

    def set_input(self, key, enable):
        with self.lock:
            self._expire()
            session = self.session
            if not session or not session.screen_key or not self._matches(session.screen_key, key):
                raise Rejected(409, "Start screen sharing before enabling controls.")
            if not enable:
                self._disable_input()
                self._notify_stream()
                return
            if not self.input_backend:
                raise Rejected(409, self.input_issue or "This desktop session does not support Relay controls.")
            if not session.input_client:
                raise Rejected(409, "Update Relay on the paired phone to use controls.")
            if not self._live_screen(session, self.clock()):
                raise Rejected(409, "Wait for the live screen to start before enabling controls.")
            if session.input_grant and session.input_grant.state in ("starting", "enabled"):
                return
            grant = InputGrant(self.input_backend())
            session.input_grant = grant
            self._notify_stream()
            threading.Thread(target=self._open_input, args=(session, grant), daemon=True).start()

    def _open_input(self, session, grant):
        try:
            grant.backend.open()
        except InputError as error:
            with self.lock:
                if self.session is session and session.input_grant is grant:
                    self._fail_input(grant, str(error))
                    self._notify_stream()
                    return
        else:
            with self.lock:
                self._expire()
                if self.session is session and session.input_grant is grant:
                    if grant.backend.closed:
                        self._fail_input(grant, "Desktop permission ended. Enable controls to reconnect.")
                    else:
                        grant.key = secrets.token_urlsafe(24)
                        grant.state = "enabled"
                        grant.message = ""
                        session.screen_bounds = self._screen_bounds(session)
                    self._notify_stream()
                    return
        grant.close()

    def _disable_input(self):
        if self.session and self.session.input_grant:
            grant = self.session.input_grant
            self.session.input_grant = None
            self.session.screen_bounds = None
            grant.close()
            self._notify_stream()

    @staticmethod
    def _fail_input(grant, message):
        grant.close()
        grant.state, grant.message, grant.key = "failed", message, ""

    def rtc_from_phone(self, stream, message):
        with self.lock:
            session = self._stream_session(stream)
            if not stream.supports_rtc or not session.screen_key:
                raise ValueError("RTC requires an active screen share.")
            stream.rtc.send(message, phone=True)

    def rtc_action(self, key, operation, body=None):
        with self.lock:
            self._expire()
            session = self.session
            if not session or not session.screen_key or not self._matches(session.screen_key, key):
                raise Rejected(401, "The screen share ended.")
            stream = session.stream
            if not stream or not stream.supports_rtc:
                raise Rejected(409, "The paired phone does not support WebRTC.")
            if operation in ("active", "input"):
                if not isinstance(body, dict) or body.get("generation") != stream.rtc.generation or not stream.rtc.answered:
                    raise Rejected(409, "RTC negotiation has ended.")
                if operation == "active":
                    enabled = body.get("active")
                    if type(enabled) is not bool:
                        raise Rejected(400, "Invalid RTC state.")
                    stream.rtc.direct = enabled
                    stream._clear_h264(request_keyframe=not enabled)
                    if session.input_grant:
                        try:
                            session.input_grant.release()
                        except InputError as error:
                            self._fail_input(session.input_grant, str(error))
                    stream.notify()
                    return {"status": "ok"}
                sequence = body.get("id")
                if not stream.rtc.direct or not stream.foreground or not self._live_screen(session, self.clock()):
                    raise Rejected(403, "Direct controls are unavailable.")
                if type(sequence) is not int or sequence <= stream.rtc.input_sequence:
                    raise Rejected(400, "Invalid input sequence.")
                stream.rtc.input_sequence = sequence
                input_body = body.get("input")
                if not isinstance(input_body, dict) or len(json.dumps(input_body).encode()) > 6144:
                    raise Rejected(400, "Invalid direct input.")
                self._apply_input(session, input_body)
                return {"status": 200, "id": sequence}
            if operation == "events":
                return {"signals": stream.rtc.drain_browser()}
            if operation == "signal":
                try:
                    stream.rtc.send(body)
                except ValueError as error:
                    raise Rejected(400, str(error)) from error
                stream.notify()
                return {"status": "ok"}
            raise Rejected(404, "RTC action unavailable.")

    def input_action(self, token, request_scope, body):
        with self.lock:
            session = self._authorized_session(token, request_scope)
            if session.stream:
                raise Rejected(409, "Send control through the live connection.")
            self._apply_input(session, body)
            return {"status": "ok"}

    def _apply_input(self, session, body):
        grant = session.input_grant
        if not grant or grant.state != "enabled" or not self._matches(grant.key, body.get("key")):
            raise Rejected(403, "Enable controls in Relay Desktop on the laptop.")
        try:
            actions = parse_actions(body.get("actions"))
            if any(action[0] in ("point", "tap-point") for action in actions):
                if session.screen_bounds != self._screen_bounds(session):
                    session.screen_bounds = None
                    grant.release()
            grant.apply(actions, self.clock(), session.screen_bounds)
        except InvalidInput as error:
            raise Rejected(400, str(error)) from error
        except InputError as error:
            self._fail_input(grant, str(error))
            raise Rejected(503, str(error)) from error
        session.expires = self.clock() + SESSION_LIFETIME

    @staticmethod
    def _matches(expected, value):
        return isinstance(value, str) and value.isascii() and secrets.compare_digest(expected, value)


def make_identity(address, directory):
    certificate = Path(directory, "certificate.pem")
    key = Path(directory, "private-key.pem")
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
        "-sha256", "-nodes", "-days", "7", "-subj", "/CN=Relay Linux Companion",
        "-addext", f"subjectAltName=IP:{address}", "-keyout", str(key), "-out", str(certificate),
    ], check=True, capture_output=True, timeout=10)
    fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(certificate.read_text())).hexdigest()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(certificate, key)
    return context, fingerprint


class PairingHandler(BaseHTTPRequestHandler):
    request_scope = None

    def log_message(self, *_args):
        pass

    def do_POST(self):
        try:
            if self.path == "/session/stream":
                self._upgrade_stream()
                return
            result = self._dispatch(self._body())
            self._reply(200, result)
        except Rejected as error:
            self._reply(error.status, {"error": error.message})
        except TimeoutError:
            self.close_connection = True

    def _stream_scope(self):
        return None

    def _upgrade_stream(self):
        if (self.headers.get("Upgrade") != UPGRADE or self.headers.get("Transfer-Encoding")
                or self.headers.get("Content-Length", "0") != "0"):
            raise Rejected(400, "Invalid live stream upgrade.")
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer":
            raise Rejected(401, "Pair with this computer first.")
        pairing = self.server.pairing
        codecs = {part.strip().lower() for part in self.headers.get("X-Relay-Codecs", "").split(",") if part.strip()}
        stream = LiveStream(self.connection, pairing, token, self._stream_scope(), supports_h264="h264" in codecs,
                            supports_rtc=self.headers.get("X-Relay-WebRTC") == "1")
        pairing.open_stream(stream)
        try:
            self.protocol_version = "HTTP/1.1"
            self.send_response(101)
            self.send_header("Connection", "Upgrade")
            self.send_header("Upgrade", UPGRADE)
            if stream.supports_rtc:
                self.send_header("X-Relay-WebRTC", "1")
            self.end_headers()
            self.wfile.flush()
            stream.run()
        except (OSError, Rejected, ValueError):
            pass
        finally:
            self.close_connection = True
            pairing.close_stream(stream)

    def _body(self):
        if self.headers.get_content_type() != "application/json":
            raise Rejected(415, "Send a JSON request.")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = 0
        limit = 6144 if self.path == "/input/events" else 2048
        if not 0 < length <= limit:
            raise Rejected(400, "The request size is invalid.")
        try:
            payload = json.loads(self.rfile.read(length))
        except (UnicodeError, ValueError) as error:
            raise Rejected(400, "The request is invalid.") from error
        if not isinstance(payload, dict):
            raise Rejected(400, "The request is invalid.")
        return payload

    def _dispatch(self, body):
        pairing = self.server.pairing
        if self.path == "/pair/request":
            request_id = pairing.request(body.get("code"), body.get("device"), self.client_address[0])
            return {"request": request_id}
        if self.path == "/pair/check":
            return pairing.check(body.get("request"))
        if self.path == "/pair/cancel":
            pairing.cancel(body.get("request"))
            return {"status": "cancelled"}
        if self.path in ("/session/status", "/session/disconnect", "/screen/frame", "/input/events"):
            scheme, _, token = self.headers.get("Authorization", "").partition(" ")
            if scheme.lower() != "bearer":
                raise Rejected(401, "Pair with this computer first.")
            if self.path == "/screen/frame":
                return pairing.screen(token, self.request_scope, body.get("after"), body.get("input"))
            if self.path == "/input/events":
                return pairing.input_action(token, self.request_scope, body)
            disconnect = self.path == "/session/disconnect"
            pairing.session_action(token, disconnect, self.request_scope)
            return {"status": "disconnected" if disconnect else "connected"}
        raise Rejected(404, "The requested action is unavailable.")

    def _reply(self, code, body):
        payload = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class PairingServer(ThreadingHTTPServer):
    def __init__(self, address, port, context, pairing, handler=PairingHandler, timeout=5):
        self.context = context
        self.pairing = pairing
        self.client_timeout = timeout
        self.connections = threading.BoundedSemaphore(24)
        super().__init__((address, port), handler)

    def get_request(self):
        client, peer = super().get_request()
        client.settimeout(self.client_timeout)
        try:
            return self.context.wrap_socket(client, server_side=True, do_handshake_on_connect=False), peer
        except OSError:
            client.close()
            raise

    def process_request(self, request, client_address):
        if not self.connections.acquire(blocking=False):
            self.close_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.connections.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.connections.release()

    def handle_error(self, request, client_address):
        # A phone can close a connection at any point, including during a TLS handshake.
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)
