import asyncio
import base64
import hashlib
import json
import os
import re
from pathlib import Path
import tempfile
import secrets
import socket
import sys
import threading
import time
from urllib.parse import urlsplit

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException, InvalidStatus, ConnectionClosed

from server import SESSION_LIFETIME, PairingHandler, PairingServer, Rejected


INVITE_SECONDS = 300
FRAME_SIZE = 32768


DEFAULT_RELAY = "wss://cachyos-x8664.tail7c3342.ts.net:8443"


def config_path():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "Relay Desktop" / "internet.json"
    return Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "relay" / "internet.json"


def load_config():
    origin = os.environ.get("RELAY_PUBLIC_URL", DEFAULT_RELAY)
    try:
        data = json.loads(config_path().read_text())
        return InternetConfig(data["origin"], data["token"], data.get("device"))
    except FileNotFoundError:
        return InternetConfig(origin)
    except (OSError, ValueError, KeyError, TypeError):
        # Keep LAN usable; don't silently replace a damaged saved credential.
        return None


def save_config(config):
    path = config_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as output:
            json.dump({"origin": config.origin, "device": config.device, "token": config.host_token}, output)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class InternetConfig:
    def __init__(self, relay_url, host_token="", device=None):
        relay = urlsplit(relay_url)
        if (relay.scheme != "wss" or not relay.hostname or relay.path not in ("", "/")
                or relay.username is not None or relay.query or relay.fragment
                or not relay_url.isascii() or any(character.isspace() for character in relay_url)
                or relay.port is not None and not 1 <= relay.port <= 65535):
            raise ValueError("Use a secure relay address like wss://relay.example.com.")
        if host_token and (len(host_token) < 32 or not host_token.isascii() or any(c.isspace() for c in host_token)):
            raise ValueError("Set RELAY_HOST_TOKEN to the relay's registration token.")
        self.origin = f"wss://{relay.netloc}"
        self.host_token = host_token
        self.device = device

    async def enroll(self):
        if self.host_token:
            return
        async with connect(self.origin + "/v1/register", proxy=None, compression=None,
                           max_size=4096, open_timeout=8, close_timeout=2) as socket:
            await socket.send(json.dumps({"version": 1}))
            data = json.loads(await asyncio.wait_for(socket.recv(), 8))
            if not isinstance(data, dict):
                raise ValueError("Invalid registration response")
            token, device = data.get("token"), data.get("device")
            if (not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
                    or not isinstance(device, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32}", device)):
                raise ValueError("Invalid registration response")
            self.host_token, self.device = token, device
            try:
                save_config(self)
            except OSError:
                self.host_token, self.device = "", None
                raise


class InternetApproval:
    def __init__(self, pairing, secret, deadline):
        self.pairing = pairing
        self.secret_hash = hashlib.sha256(secret.encode("ascii")).digest()
        self.deadline = deadline
        self.lock = threading.Lock()
        self.request_id = None
        self.closed = False

    def request(self, supplied, device):
        with self.lock:
            if self.closed or self.request_id or time.monotonic() >= self.deadline:
                raise Rejected(410, "Get a new internet invitation from the computer.")
            if not isinstance(supplied, str) or len(supplied) != 43 or not supplied.isascii():
                raise Rejected(403, "The internet invitation is invalid.")
            digest = hashlib.sha256(supplied.encode("ascii")).digest()
            if not secrets.compare_digest(self.secret_hash, digest):
                raise Rejected(403, "The internet invitation is invalid.")
            self.request_id = self.pairing.request_internet(device)
            return self.request_id

    def close(self):
        with self.lock:
            self.closed = True
            if self.request_id:
                self.pairing.cancel(self.request_id)


class InternetPairingHandler(PairingHandler):
    protocol_version = "HTTP/1.1"

    def _stream_scope(self):
        approval = self.server.internet_approval
        if not approval.request_id or approval.closed:
            raise Rejected(401, "Use a valid internet invitation first.")
        return approval.request_id

    def _dispatch(self, body):
        approval = self.server.internet_approval
        if self.path == "/pair/request":
            return {"request": approval.request(body.get("invite"), body.get("device"))}
        self.request_scope = self._stream_scope()
        if self.path in ("/pair/check", "/pair/cancel"):
            if not self.server.pairing._matches(self.request_scope, body.get("request")):
                raise Rejected(401, "The pairing request is unavailable.")
        return super()._dispatch(body)


class InternetInvitation:
    def __init__(self, config, pairing, context, fingerprint, lifetime=INVITE_SECONDS):
        self.config = config
        self.pairing = pairing
        self.context = context
        self.room = secrets.token_urlsafe(32)
        secret = secrets.token_urlsafe(32)
        self.deadline = time.monotonic() + lifetime
        self.approval = InternetApproval(pairing, secret, self.deadline)
        payload = json.dumps({
            "relay": config.origin, "room": self.room, "secret": secret, "fingerprint": fingerprint,
        }, separators=(",", ":"))
        self.invitation = "relay-invite-v1:" + base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
        self.state = "starting"
        self.error = ""
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.loop = None
        self.task = None
        threading.Thread(target=self._run, daemon=True).start()

    def snapshot(self):
        if self.stop.is_set():
            return "closed", 0
        return self.state, max(0, int(self.deadline - time.monotonic()))

    def close(self):
        self.stop.set()
        self.state = "closed"
        self.approval.close()
        with self.lock:
            if self.loop is not None:
                self.loop.call_soon_threadsafe(self.task.cancel)

    def _run(self):
        try:
            asyncio.run(self._tunnel())
        except asyncio.CancelledError:
            pass
        except (OSError, WebSocketException, ValueError, asyncio.TimeoutError) as error:
            self.error = "Could not reach the relay. Check your internet connection."
            if isinstance(error, PermissionError):
                self.error = "Could not save this laptop credential. Check local file permissions."
            elif isinstance(error, InvalidStatus):
                code = error.response.status_code
                if code == 403:
                    self.error = "This laptop credential is invalid or revoked. Contact the relay operator."
                elif code == 429:
                    self.error = "Registration limit reached. Try again in an hour."
            elif isinstance(error, ConnectionClosed) and error.rcvd:
                if error.rcvd.code == 1013:
                    self.error = "The relay is full or this laptop already has an invitation. Try later."
                elif error.rcvd.code == 1008:
                    self.error = "The relay ended access: credential revoked or session traffic limit reached."
            if not self.stop.is_set():
                self.state = "failed"
        finally:
            self.approval.close()

    async def _tunnel(self):
        with self.lock:
            self.loop = asyncio.get_running_loop()
            self.task = asyncio.current_task()
        try:
            if self.stop.is_set():
                return
            with PairingServer("127.0.0.1", 0, self.context, self.pairing,
                               InternetPairingHandler, SESSION_LIFETIME + 1) as server:
                server.internet_approval = self.approval
                threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
                try:
                    await self._relay(server.server_port)
                finally:
                    server.shutdown()
        finally:
            with self.lock:
                self.loop = None
                self.task = None

    async def _relay(self, local_port):
        await self.config.enroll()
        headers = {"Authorization": f"Bearer {self.config.host_token}"}
        url = f"{self.config.origin}/v1/host/{self.room}"
        async with connect(url, additional_headers=headers, proxy=None, compression=None, max_size=FRAME_SIZE,
                           max_queue=4, open_timeout=8, close_timeout=2) as websocket:
            sock = websocket.transport.get_extra_info("socket") if websocket.transport else None
            if sock is not None:
                try:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError:
                    pass
            if await asyncio.wait_for(websocket.recv(), 8) != "ready":
                raise ValueError("The relay did not register the invitation.")
            self.state = "ready"
            try:
                event = await asyncio.wait_for(websocket.recv(), max(0, self.deadline - time.monotonic()))
            except (asyncio.TimeoutError, WebSocketException):
                if time.monotonic() + 1 < self.deadline and not self.stop.is_set():
                    raise
                self.state = "expired"
                return
            if event != "paired" or time.monotonic() >= self.deadline:
                self.state = "expired"
                return
            self.state = "attached"
            await self._forward(websocket, local_port)
            if not self.stop.is_set():
                self.state = "ended"

    async def _forward(self, websocket, local_port):
        local_read, local_write = await asyncio.open_connection("127.0.0.1", local_port, family=socket.AF_INET)
        local_sock = local_write.get_extra_info("socket")
        if local_sock is not None:
            try:
                local_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

        async def to_companion():
            async for data in websocket:
                if not isinstance(data, bytes):
                    return
                local_write.write(data)
                await local_write.drain()

        async def to_phone():
            while True:
                data = await local_read.read(FRAME_SIZE)
                if not data:
                    return
                await websocket.send(data)

        pumps = [asyncio.create_task(to_companion()), asyncio.create_task(to_phone())]
        try:
            await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in pumps:
                task.cancel()
            await asyncio.gather(*pumps, return_exceptions=True)
            local_write.close()
            await local_write.wait_closed()
