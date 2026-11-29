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


CODE_LIFETIME = 300
APPROVAL_LIFETIME = 90
SESSION_LIFETIME = 45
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
    screen_frame: str = ""
    screen_sequence: int = 0
    screen_time: float = 0


class Rejected(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message
        super().__init__(message)


class Pairing:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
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
            self.session = None
            self.approval = None
            self._new_code()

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
                return {"status": "approved", "token": self.session.token, "computer": socket.gethostname()}
            if self.approval and self._matches(self.approval.request_id, request_id):
                return {"status": self.approval.status if self.approval.status != "approved" else "expired"}
            return {"status": "expired"}

    def cancel(self, request_id):
        with self.lock:
            self._expire()
            matches_session = self.session and self._matches(self.session.request_id, request_id)
            matches_approval = self.approval and self._matches(self.approval.request_id, request_id)
            if matches_session or matches_approval:
                self.session = None
                self.approval = None
                self._new_code()

    def disconnect(self):
        with self.lock:
            self.session = None
            self.approval = None
            self._new_code()

    def session_action(self, token, disconnect=False, request_scope=None):
        with self.lock:
            self._authorized_session(token, request_scope)
            if disconnect:
                self.session = None
                self.approval = None
                self._new_code()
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
            self.session.screen_key = secrets.token_urlsafe(24)
            self.session.screen_frame = ""
            return self.session.screen_key

    def stop_screen(self, key):
        with self.lock:
            self._expire()
            if self.session and self.session.screen_key and self._matches(self.session.screen_key, key):
                self.session.screen_key = ""
                self.session.screen_frame = ""

    def publish_screen(self, key, frame):
        if not isinstance(frame, str) or len(frame) > 94_000:
            raise Rejected(400, "The screen frame is too large.")
        try:
            data = base64.b64decode(frame, validate=True)
        except (ValueError, binascii.Error) as error:
            raise Rejected(400, "The screen frame is invalid.") from error
        if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
            raise Rejected(400, "The screen frame is invalid.")
        with self.lock:
            self._expire()
            if not self.session or not self.session.screen_key or not self._matches(self.session.screen_key, key):
                raise Rejected(409, "Screen sharing ended.")
            self.session.screen_frame = frame
            self.session.screen_sequence += 1
            self.session.screen_time = self.clock()

    def screen(self, token, request_scope, after):
        with self.lock:
            session = self._authorized_session(token, request_scope)
            now = self.clock()
            session.expires = now + SESSION_LIFETIME
            if not session.screen_key or not session.screen_frame or now - session.screen_time > 4:
                return {"sharing": False}
            result = {"sharing": True, "sequence": session.screen_sequence}
            if session.screen_sequence != after:
                result["frame"] = session.screen_frame
            return result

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
            result = self._dispatch(self._body())
            self._reply(200, result)
        except Rejected as error:
            self._reply(error.status, {"error": error.message})
        except TimeoutError:
            self.close_connection = True

    def _body(self):
        if self.headers.get_content_type() != "application/json":
            raise Rejected(415, "Send a JSON request.")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = 0
        if not 0 < length <= 2048:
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
        if self.path in ("/session/status", "/session/disconnect", "/screen/frame"):
            scheme, _, token = self.headers.get("Authorization", "").partition(" ")
            if scheme.lower() != "bearer":
                raise Rejected(401, "Pair with this computer first.")
            if self.path == "/screen/frame":
                return pairing.screen(token, self.request_scope, body.get("after"))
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
