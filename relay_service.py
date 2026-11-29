"""An outbound WebSocket relay for Relay internet pairing."""

import argparse
import asyncio
import logging
import hashlib
import json
import sqlite3
import time
import os
import re
import secrets
import ssl
from dataclasses import dataclass

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed


ROOM_PATH = re.compile(r"/v1/(host|join)/([A-Za-z0-9_-]{43})")
MAX_FRAME_BYTES = 32768
MAX_ROOM_BYTES = 512 * 1024 * 1024
INVITE_SECONDS = 300
MAX_SESSION_SECONDS = 1800


@dataclass
class Room:
    phone: asyncio.Future
    transferred: int = 0


class DeviceStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS devices (id TEXT PRIMARY KEY, digest TEXT UNIQUE, revoked INTEGER DEFAULT 0)")
        self.db.commit()

    def register(self):
        device, token = secrets.token_urlsafe(24), secrets.token_urlsafe(32)
        self.db.execute("INSERT INTO devices(id, digest) VALUES (?, ?)",
                        (device, hashlib.sha256(token.encode()).hexdigest()))
        self.db.commit()
        return {"device": device, "token": token}

    def owner(self, token):
        row = self.db.execute("SELECT id FROM devices WHERE digest=? AND revoked=0",
                              (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        return row[0] if row else None

    def revoke(self, device):
        self.db.execute("UPDATE devices SET revoked=1 WHERE id=?", (device,))
        self.db.commit()

    def active(self, device):
        return self.db.execute("SELECT 1 FROM devices WHERE id=? AND revoked=0", (device,)).fetchone() is not None


class Relay:
    def __init__(self, host_token="", max_rooms=5, invite_seconds=INVITE_SECONDS, devices=None, trusted_proxy=False):
        if not devices and (len(host_token) < 32 or not host_token.isascii() or any(c.isspace() for c in host_token)):
            raise ValueError("Set RELAY_HOST_TOKEN to at least 32 random ASCII characters.")
        self.host_token = f"Bearer {host_token}" if host_token and devices is None else None
        self.devices = devices
        self.trusted_proxy = trusted_proxy
        self.registrations = []
        self.owners = {}
        self.max_rooms = max_rooms
        self.invite_seconds = invite_seconds
        self.rooms = {}

    def check_upgrade(self, connection, request):
        if request.path == "/healthz":
            return connection.respond(200, "ok\n")
        if request.path == "/v1/register" and self.devices:
            now = time.monotonic()
            self.registrations = [(stamp, ip) for stamp, ip in self.registrations if now - stamp < 3600]
            peer = connection.remote_address[0]
            # Trust only Funnel's loopback proxy, which replaces X-Forwarded-For.
            if self.trusted_proxy and peer in ("127.0.0.1", "::1"):
                forwarded = request.headers.get_all("X-Forwarded-For")
                if len(forwarded) == 1:
                    peer = forwarded[0]
            if len(self.registrations) >= 100 or sum(ip == peer for _, ip in self.registrations) >= 5:
                return connection.respond(429, "Registration limit reached; try later\n")
            self.registrations.append((now, peer))
            return None
        match = ROOM_PATH.fullmatch(request.path)
        if not match:
            return connection.respond(404, "Relay endpoint unavailable\n")
        role, room_id = match.groups()
        if role == "host":
            credentials = request.headers.get_all("Authorization")
            if len(credentials) != 1 or not credentials[0].isascii() or not credentials[0].startswith("Bearer "):
                return connection.respond(403, "Companion authorization required\n")
            token = credentials[0].removeprefix("Bearer ")
            owner = self.devices.owner(token) if self.devices else None
            legacy = self.host_token and secrets.compare_digest(credentials[0], self.host_token)
            if not owner and not legacy:
                return connection.respond(403, "Credential invalid or revoked\n")
            connection.device_owner = owner
        elif room_id not in self.rooms:
            return connection.respond(404, "Invitation unavailable\n")
        return None

    async def handle(self, connection: ServerConnection):
        if connection.request.path == "/v1/register":
            try:
                message = json.loads(await asyncio.wait_for(connection.recv(), 5))
                if message != {"version": 1}:
                    await connection.close(1008, "Unsupported registration")
                    return
                await connection.send(json.dumps(self.devices.register()))
            except (ValueError, ConnectionClosed, asyncio.TimeoutError):
                pass
            finally:
                await connection.close()
            return
        role, room_id = ROOM_PATH.fullmatch(connection.request.path).groups()
        if role == "join":
            room = self.rooms.get(room_id)
            if not room or room.phone.done():
                await connection.close(1008, "Invitation unavailable")
                return
            room.phone.set_result(connection)
            await connection.wait_closed()
            return
        owner = getattr(connection, "device_owner", None)
        if owner and not self.devices.active(owner):
            await connection.close(1008, "Credential revoked")
            return
        if room_id in self.rooms or len(self.rooms) >= self.max_rooms or owner and owner in self.owners:
            await connection.close(1013, "Relay is busy")
            return
        room = Room(asyncio.get_running_loop().create_future())
        self.rooms[room_id] = room
        if owner:
            self.owners[owner] = connection

        async def watch_revocation():
            while True:
                await asyncio.sleep(1)
                if owner and not self.devices.active(owner):
                    await connection.close(1008, "Credential revoked")
                    return

        watcher = asyncio.create_task(watch_revocation())
        host_closed = asyncio.create_task(connection.wait_closed())
        phone = None
        try:
            await connection.send("ready")
            done, _ = await asyncio.wait(
                {room.phone, host_closed}, timeout=self.invite_seconds, return_when=asyncio.FIRST_COMPLETED,
            )
            if room.phone not in done or host_closed in done:
                return
            phone = room.phone.result()
            await asyncio.gather(connection.send("paired"), phone.send("paired"))
            await asyncio.wait_for(self.forward(connection, phone, room), MAX_SESSION_SECONDS)
        except (ConnectionClosed, asyncio.TimeoutError):
            pass
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
            if owner:
                self.owners.pop(owner, None)
            self.rooms.pop(room_id, None)
            host_closed.cancel()
            if phone is None and room.phone.done():
                phone = room.phone.result()
            if phone is not None:
                await asyncio.gather(connection.close(), phone.close())
            else:
                await connection.close(1000, "Invitation closed")

    @staticmethod
    async def forward(host, phone, room):
        async def copy(source, destination):
            async for frame in source:
                if not isinstance(frame, bytes):
                    await source.close(1003, "Only tunnel data can be sent")
                    return
                room.transferred += len(frame)
                if room.transferred > MAX_ROOM_BYTES:
                    await source.close(1008, "Pairing traffic limit reached")
                    return
                await destination.send(frame)

        pumps = [asyncio.create_task(copy(host, phone)), asyncio.create_task(copy(phone, host))]
        try:
            await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in pumps:
                task.cancel()
            await asyncio.gather(*pumps, return_exceptions=True)


async def run(options, relay):
    tls = None
    if options.cert:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(options.cert, options.key)
    async with serve(relay.handle, options.bind, options.port, ssl=tls, process_request=relay.check_upgrade,
                     compression=None, max_size=MAX_FRAME_BYTES, max_queue=4, open_timeout=5):
        logging.info("Relay listening on %s:%s", options.bind, options.port)
        await asyncio.Future()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--cert", help="TLS certificate chain file when serving WSS directly")
    parser.add_argument("--key", help="TLS private key file when serving WSS directly")
    parser.add_argument("--database", help="SQLite device credential database; enables public registration")
    parser.add_argument("--revoke-device", help="Revoke a device ID in --database and exit")
    parser.add_argument("--trusted-proxy", action="store_true", help="Trust Funnel forwarded IP on loopback only")
    parser.add_argument("--max-rooms", type=int, default=5)
    args = parser.parse_args()
    if args.max_rooms < 1:
        parser.error("--max-rooms must be positive")
    if args.trusted_proxy and args.bind not in ("127.0.0.1", "::1"):
        parser.error("--trusted-proxy requires a loopback bind address")
    if args.revoke_device and not args.database:
        parser.error("--revoke-device requires --database")
    devices = DeviceStore(args.database) if args.database else None
    if args.revoke_device:
        devices.revoke(args.revoke_device)
        return
    if bool(args.cert) != bool(args.key):
        parser.error("--cert and --key must be used together")
    try:
        relay = Relay(os.environ.get("RELAY_HOST_TOKEN", ""), max_rooms=args.max_rooms, devices=devices, trusted_proxy=args.trusted_proxy)
    except ValueError as error:
        parser.error(str(error))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    # Connection paths contain short-lived invitation routing identifiers.
    logging.getLogger("websockets.server").setLevel(logging.WARNING)
    try:
        asyncio.run(run(args, relay))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
