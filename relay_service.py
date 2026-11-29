"""An outbound WebSocket relay for Relay internet pairing."""

import argparse
import asyncio
import logging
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


class Relay:
    def __init__(self, host_token, max_rooms=64, invite_seconds=INVITE_SECONDS):
        if len(host_token) < 32 or not host_token.isascii() or any(c.isspace() for c in host_token):
            raise ValueError("Set RELAY_HOST_TOKEN to at least 32 random ASCII characters.")
        self.host_token = f"Bearer {host_token}"
        self.max_rooms = max_rooms
        self.invite_seconds = invite_seconds
        self.rooms = {}

    def check_upgrade(self, connection, request):
        match = ROOM_PATH.fullmatch(request.path)
        if not match:
            return connection.respond(404, "Relay endpoint unavailable\n")
        role, room_id = match.groups()
        if role == "host":
            credentials = request.headers.get_all("Authorization")
            if (len(credentials) != 1 or not credentials[0].isascii()
                    or not secrets.compare_digest(credentials[0], self.host_token)):
                return connection.respond(403, "Companion authorization required\n")
        elif room_id not in self.rooms:
            return connection.respond(404, "Invitation unavailable\n")
        return None

    async def handle(self, connection: ServerConnection):
        role, room_id = ROOM_PATH.fullmatch(connection.request.path).groups()
        if role == "join":
            room = self.rooms.get(room_id)
            if not room or room.phone.done():
                await connection.close(1008, "Invitation unavailable")
                return
            room.phone.set_result(connection)
            await connection.wait_closed()
            return
        if room_id in self.rooms or len(self.rooms) >= self.max_rooms:
            await connection.close(1013, "Relay is busy")
            return
        room = Room(asyncio.get_running_loop().create_future())
        self.rooms[room_id] = room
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
    args = parser.parse_args()
    if bool(args.cert) != bool(args.key):
        parser.error("--cert and --key must be used together")
    try:
        relay = Relay(os.environ.get("RELAY_HOST_TOKEN", ""))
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
