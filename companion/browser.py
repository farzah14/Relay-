"""Launch the local Relay pairing dashboard in the default browser."""

import base64
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import ipaddress
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlencode
import webbrowser

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
import qrcode
from qrcode.image.svg import SvgPathFillImage

from internet import InternetConfig, InternetInvitation, load_config, save_config
from remote_input import desktop_input, probe_desktop
from server import Pairing, PairingServer, Rejected, default_address, private_address


ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "web"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/rtc.js": ("rtc.js", "text/javascript; charset=utf-8"),
    "/frame-worker.js": ("frame-worker.js", "text/javascript; charset=utf-8"),
    "/relay.png": ("relay.png", "image/png"),
}
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
          "img-src 'self' data:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")


@contextmanager
def windows_system_dlls():
    bundle = getattr(sys, "_MEIPASS", None)
    if not bundle:
        yield
        return
    import ctypes
    set_dll_directory = ctypes.windll.kernel32.SetDllDirectoryW
    set_dll_directory(None)
    try:
        yield
    finally:
        set_dll_directory(bundle)


def windows_lan_address():
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    # Only active hardware adapters: VPN and virtual interfaces can own the default IPv4 route.
    command = (
        "$ErrorActionPreference = 'Stop'; "
        "$nics = @(Get-NetAdapter -Physical | Where-Object InterfaceOperationalStatus -eq 1 "
        "  | Sort-Object @{Expression = {$_.InterfaceType -ne 71}}, InterfaceIndex); "
        "if ($nics) { "
        "  $ips = @(Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred); "
        "  foreach ($nic in $nics) { "
        "    $ips | Where-Object InterfaceIndex -eq $nic.InterfaceIndex | Select-Object -ExpandProperty IPAddress "
        "  } "
        "}"
    )
    try:
        with windows_system_dlls():
            result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", command],
                                    stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    addresses = []
    for line in result.stdout.decode("ascii", errors="replace").splitlines():
        try:
            addresses.append(private_address(line.strip()))
        except ValueError:
            continue
    if not addresses:
        return None
    try:
        routed = default_address()
    except (ValueError, OSError):
        routed = None
    return routed if routed in addresses else addresses[0]


def local_address():
    if sys.platform == "win32":
        return windows_lan_address()
    try:
        return default_address()
    except (ValueError, OSError):
        try:
            interfaces = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
        except OSError:
            return None
        for interface in interfaces:
            try:
                return private_address(interface[4][0])
            except ValueError:
                continue
    return None


def identity(address, directory):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Relay Desktop")])
    now = datetime.now(timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=7))
                   .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(address))]), False)
                   .sign(key, hashes.SHA256()))
    key_file = Path(directory, "key.pem")
    cert_file = Path(directory, "certificate.pem")
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    cert_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert_file, key_file)
    return context, certificate.fingerprint(hashes.SHA256()).hex()


@lru_cache(maxsize=4)
def qr_image(address, fingerprint, code):
    uri = "relay://pair?" + urlencode({"address": address, "fingerprint": fingerprint, "code": code})
    image = qrcode.make(uri, image_factory=SvgPathFillImage, box_size=5, border=4)
    return "data:image/svg+xml;base64," + base64.b64encode(image.to_string()).decode("ascii")


def compatibility_summary(capabilities, input_backend=None, address=None):
    if capabilities is None:
        platform = getattr(input_backend, "platform", None)
        controls = "available" if input_backend else "unavailable"
        return {
            "sessionType": platform.lower() if platform else "unknown",
            "sessionLabel": platform or "Unknown",
            "controls": controls,
            "pointer": bool(input_backend),
            "keyboard": bool(input_backend),
            "clipboard": None,
            "lanAvailable": bool(address),
            "problems": [],
            "summary": (
                f"{platform} session ready for screen sharing and remote controls."
                if input_backend
                else "Remote controls are unavailable in this session. View-only screen sharing remains available."
            ),
        }

    controls = capabilities["controls"]
    label = capabilities["sessionLabel"]
    if controls == "available":
        summary = f"{label} session ready for screen sharing and remote controls."
    elif controls == "partial":
        parts = [name for name, supported in (("touchpad", capabilities["pointer"]), ("keyboard", capabilities["keyboard"])) if supported]
        summary = f"{label} session ready for screen sharing and {' and '.join(parts)} control."
    elif controls == "inconclusive":
        summary = f"{label} portal check timed out. You can still pair, share your screen, and try enabling controls."
    else:
        summary = f"Remote controls are unavailable in this {label} session. Pairing and view-only screen sharing remain available."

    return {
        "sessionType": capabilities["sessionType"],
        "sessionLabel": label,
        "controls": controls,
        "pointer": capabilities["pointer"],
        "keyboard": capabilities["keyboard"],
        "clipboard": capabilities["clipboard"],
        "lanAvailable": bool(address),
        "problems": list(capabilities.get("problems", [])),
        "summary": summary,
    }


def input_issue_message(capabilities):
    if not capabilities or capabilities.get("controls") != "unavailable":
        return None
    problems = capabilities.get("problems") or []
    return problems[0]["detail"] if problems else None


class Dashboard:
    def __init__(self, pairing, address, context, fingerprint, capabilities=None):
        self.pairing = pairing
        self.address = address
        self.context = context
        self.fingerprint = fingerprint
        self.capabilities = capabilities
        self.token = secrets.token_urlsafe(32)
        self.invite = None
        self.config = load_config()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.last_activity = time.monotonic()
        self.computer = socket.gethostname()

    def state(self):
        with self.lock:
            status = self.pairing.snapshot()
            pending = status["pending"]
            invite_status, invite_time = self.invite.snapshot() if self.invite else ("idle", 0)
            live_code = self.address and not (pending or status["connected"] or status["locked"]) and status["seconds"] > 0
            return {
                "computer": self.computer, "address": self.address,
                "computerId": " ".join(self.fingerprint[i:i + 4].upper() for i in range(0, 16, 4)),
                "code": status["code"] if live_code else None, "seconds": status["seconds"] if live_code else 0,
                "qr": qr_image(self.address, self.fingerprint, status["code"]) if live_code else None,
                "pending": dict(zip(("id", "device", "connection"), pending)) if pending else None,
                "connected": status["connected"], "relay": self.config.origin if self.config else None,
                "sessionId": status["session_id"], "sharing": status["sharing"],
                "rtcClient": status["rtc_client"], "input": status["input"], "inputClient": status["input_client"], "inputReady": status["input_ready"],
                "compatibility": compatibility_summary(self.capabilities, self.pairing.input_backend, self.address),
                "invite": {"state": invite_status, "seconds": invite_time,
                           "error": self.invite.error if self.invite else ""},
            }

    def action(self, path, body):
        with self.lock:
            pending = self.pairing.snapshot()["pending"]
            if path in ("/api/rtc/signal", "/api/rtc/events", "/api/rtc/input", "/api/rtc/active"):
                return self.pairing.rtc_action(body.get("key"), path.rsplit("/", 1)[1], body.get("signal") if path.endswith("/signal") else body)
            if path == "/api/screen/start":
                return {
                    "key": self.pairing.start_screen(body.get("sessionId")),
                    "codec": self.pairing.screen_codec(),
                }
            elif path == "/api/screen/stop":
                self.pairing.stop_screen(body.get("key"))
            elif path == "/api/screen/frame":
                return self.pairing.publish_screen(body.get("key"), body.get("frame"), body.get("source"))
            elif path in ("/api/input/enable", "/api/input/disable"):
                self.pairing.set_input(body.get("key"), path == "/api/input/enable")
            elif path in ("/api/approve", "/api/decline"):
                request_id = body.get("id")
                if (not pending or not isinstance(request_id, str) or not request_id.isascii()
                        or not secrets.compare_digest(pending[0], request_id)):
                    raise Rejected(409, "That pairing request has expired.")
                self.pairing.decide(pending[0], path == "/api/approve")
            elif path == "/api/refresh":
                self.pairing.refresh()
            elif path == "/api/disconnect":
                self.pairing.disconnect()
                if self.invite:
                    self.invite.close()
            elif path == "/api/configure":
                if pending or self.pairing.snapshot()["connected"]:
                    raise Rejected(409, "Finish or disconnect the current pairing first.")
                address, token = body.get("address"), body.get("token", "")
                if not isinstance(address, str) or not isinstance(token, str):
                    raise Rejected(400, "Enter the relay address and registration token.")
                try:
                    config = InternetConfig(address.strip(), token.strip())
                except ValueError as error:
                    raise Rejected(400, str(error)) from error
                if self.invite:
                    self.invite.close()
                self.invite = None
                if config.host_token:
                    try:
                        save_config(config)
                    except OSError as error:
                        raise Rejected(500, "Could not save relay settings. Check local file permissions.") from error
                self.config = config
            elif path == "/api/create-invite":
                if not self.config:
                    raise Rejected(409, "Add your hosted relay first.")
                if pending or self.pairing.snapshot()["connected"]:
                    raise Rejected(409, "Finish or disconnect the current pairing first.")
                if self.invite:
                    self.invite.close()
                self.invite = InternetInvitation(self.config, self.pairing, self.context, self.fingerprint)
            elif path == "/api/read-invite":
                if not self.invite or self.invite.snapshot()[0] != "ready" or time.monotonic() >= self.invite.deadline:
                    raise Rejected(409, "Create a fresh invitation on this page.")
                return {"invitation": self.invite.invitation}
            elif path == "/api/cancel-invite":
                if self.invite:
                    self.invite.close()
            elif path == "/api/stop":
                self.pairing.disconnect()
                self.stop.set()
            else:
                raise Rejected(404, "This action is unavailable.")
        return {"ok": True}

    def close(self):
        if self.invite:
            self.invite.close()
        self.pairing.disconnect()


def _pos_int(value):
    if value and value.isascii() and value.isdecimal() and len(value) <= 5:
        parsed = int(value)
        if parsed > 0:
            return parsed
    return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def handle(self):
        try:
            super().handle()
        except (TimeoutError, OSError):
            self.close_connection = True

    def log_message(self, *_args):
        pass

    def authorize(self, post=False):
        if self.headers.get("Host") != self.server.origin.removeprefix("http://"):
            raise Rejected(421, "Open the dashboard from the Relay Desktop app.")
        if post and self.headers.get("Origin") != self.server.origin:
            raise Rejected(403, "This action must come from the Relay dashboard.")
        if self.path in STATIC and not post:
            return
        given = self.headers.get("Authorization", "")
        if not given.isascii() or not secrets.compare_digest(given, "Bearer " + self.server.dashboard.token):
            raise Rejected(401, "Reopen Relay Desktop to access pairing.")
        self.server.dashboard.last_activity = time.monotonic()

    def do_GET(self):
        try:
            self.authorize()
            if self.path in STATIC:
                name, mime = STATIC[self.path]
                self.reply(200, (ASSETS / name).read_bytes(), mime)
            elif self.path == "/api/state":
                self.json_reply(200, self.server.dashboard.state())
            else:
                raise Rejected(404, "This page is unavailable.")
        except Rejected as error:
            self.json_reply(error.status, {"error": error.message})

    def do_POST(self):
        try:
            self.authorize(post=True)
            length = self.headers.get("Content-Length", "")
            content_type = self.headers.get_content_type()
            is_frame = self.path == "/api/screen/frame"
            if is_frame and content_type in ("image/jpeg", "video/h264", "application/octet-stream"):
                if not length.isascii() or not length.isdecimal() or len(length) > 6 or int(length) > 262_144:
                    raise Rejected(400, "Invalid dashboard request.")
                size = int(length)
                data = self.rfile.read(size) if size else b""
                if len(data) != size:
                    raise Rejected(400, "Invalid dashboard request.")
                surface = self.headers.get("X-Relay-Surface", "")
                width = _pos_int(self.headers.get("X-Relay-Width"))
                height = _pos_int(self.headers.get("X-Relay-Height"))
                source = {"surface": surface, "width": width, "height": height} if surface else None
                fw = _pos_int(self.headers.get("X-Relay-Frame-Width"))
                fh = _pos_int(self.headers.get("X-Relay-Frame-Height"))
                frame_size = (fw, fh) if fw and fh else None
                keyframe = self.headers.get("X-Relay-Keyframe") == "1"
                result = self.server.dashboard.pairing.publish_screen_binary(
                    self.headers.get("X-Relay-Key", ""), data, content_type, source, frame_size, keyframe,
                )
                self.json_reply(200, result)
                return
            limit = 96_000 if is_frame else 65536 if self.path == "/api/rtc/signal" else 8192 if self.path == "/api/rtc/input" else 4096
            if not length.isascii() or not length.isdecimal() or len(length) > 6 or not 0 < int(length) <= limit or content_type != "application/json":
                raise Rejected(400, "Invalid dashboard request.")
            try:
                body = json.loads(self.rfile.read(int(length)))
            except (ValueError, UnicodeError) as error:
                raise Rejected(400, "Invalid dashboard request.") from error
            if not isinstance(body, dict):
                raise Rejected(400, "Invalid dashboard request.")
            if is_frame:
                result = self.server.dashboard.pairing.publish_screen(
                    body.get("key"), body.get("frame"), body.get("source"),
                )
            else:
                result = self.server.dashboard.action(self.path, body)
            self.json_reply(200, result)
        except Rejected as error:
            self.json_reply(error.status, {"error": error.message})

    def json_reply(self, status, value):
        self.reply(status, json.dumps(value).encode(), "application/json")

    def reply(self, status, body, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", POLICY)
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)


def serve(server, resources):
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True)
    thread.start()
    resources.callback(server.shutdown)


def open_browser(url):
    if sys.platform == "win32":
        with windows_system_dlls():
            return webbrowser.open(url)
    # Launch system programs with their library paths, outside the frozen app bundle.
    custom = os.environ.pop("LD_LIBRARY_PATH", None)
    original = os.environ.get("LD_LIBRARY_PATH_ORIG")
    if original:
        os.environ["LD_LIBRARY_PATH"] = original
    try:
        return webbrowser.open(url)
    finally:
        os.environ.pop("LD_LIBRARY_PATH", None)
        if custom:
            os.environ["LD_LIBRARY_PATH"] = custom


def launch_browser(url, opener=open_browser):
    try:
        opened = opener(url)
    except (webbrowser.Error, OSError):
        opened = False
    if not opened:
        print(
            "Could not open your web browser automatically.\n"
            "Open this URL in Edge, Firefox, Chrome, or Chromium to continue:\n"
            f"  {url}\n"
            "Press Ctrl+C to stop Relay Desktop.",
            file=sys.stderr,
            flush=True,
        )
    return bool(opened)


def main():
    with ExitStack() as resources:
        address = local_address()
        directory = resources.enter_context(tempfile.TemporaryDirectory(prefix="relay-browser-"))
        context, fingerprint = identity(address or "127.0.0.1", directory)
        capabilities = probe_desktop()
        pairing = Pairing(
            input_backend=desktop_input(capabilities),
            input_issue=input_issue_message(capabilities),
        )
        endpoint = None
        if address:
            try:
                local = resources.enter_context(PairingServer(address, 0, context, pairing))
            except OSError:
                if sys.platform != "win32":
                    raise
            else:
                serve(local, resources)
                endpoint = f"{address}:{local.server_port}"
        dashboard = Dashboard(pairing, endpoint, context, fingerprint, capabilities=capabilities)
        resources.callback(dashboard.close)
        browser = resources.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        browser.dashboard = dashboard
        browser.origin = f"http://127.0.0.1:{browser.server_port}"
        serve(browser, resources)
        url = f"{browser.origin}/#{dashboard.token}"
        launch_browser(url)
        try:
            while not dashboard.stop.wait(0.2):
                pairing.tick()
                if time.monotonic() - dashboard.last_activity > 180:
                    break
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
