"""Frame and control multiplexing inside the paired TLS connection."""

import json
import select
import socket
import ssl
import struct
import time
from collections import deque


UPGRADE = "relay-stream/1"
HEADER = struct.Struct("!cI")
INPUT_LIMIT = 6144
VIDEO_CHUNK = 4096
VIDEO_WINDOW = 3
VIDEO_WINDOW_BYTES = 96_000
MIN_FRAME_BYTES = 8_000
INITIAL_FRAME_BYTES = 32_000
MAX_FRAME_BYTES = 70_500
VIDEO_ACK_BUDGET = 0.180
MIN_FRAME_INTERVAL = 50
POLL_SECONDS = 0.010
IDLE_SECONDS = 16


def packet(kind, payload):
    return HEADER.pack(kind, len(payload)) + payload


def json_packet(kind, value):
    return packet(kind, json.dumps(value, separators=(",", ":")).encode())


class LiveStream:
    def __init__(self, connection, pairing, token, scope):
        self.connection = connection
        self.pairing = pairing
        self.token = token
        self.scope = scope
        self.foreground = True
        self.last_received = time.monotonic()
        self.video_sent = deque()
        self.video_pending_bytes = 0
        self.video_current = None
        self.video_remaining = b""
        self.frame_interval = MIN_FRAME_INTERVAL
        self.frame_byte_limit = INITIAL_FRAME_BYTES
        self.last_status = None
        self.last_sequence = -1
        self.incoming = bytearray()
        self.replies = deque()

    def run(self):
        # One owner calls OpenSSL for both directions. A partial frame write
        # leaves the read direction available for incoming pointer actions.
        self.connection.setblocking(False)
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        outgoing = memoryview(b"")
        read_needs_write = write_needs_read = False
        while True:
            now = time.monotonic()
            oldest_frame = self.video_sent[0] if self.video_sent else self.video_current
            if self.foreground and (now - self.last_received >= IDLE_SECONDS
                                    or oldest_frame and now - oldest_frame[0] >= IDLE_SECONDS):
                return
            if not outgoing:
                outgoing = memoryview(self.next_packet())
            reads, writes, _ = select.select(
                [self.connection],
                [self.connection] if read_needs_write or (outgoing and not write_needs_read) else [],
                [], POLL_SECONDS if not self.connection.pending() else 0,
            )
            readable = bool(reads) or bool(self.connection.pending())
            if readable or (read_needs_write and writes):
                try:
                    data = self.connection.recv(16384)
                    if not data:
                        return
                    read_needs_write = False
                    self.receive(data)
                except ssl.SSLWantReadError:
                    read_needs_write = False
                except ssl.SSLWantWriteError:
                    read_needs_write = True
            if outgoing and (writes or (write_needs_read and readable)):
                try:
                    sent = self.connection.send(outgoing)
                    if not sent:
                        return
                    outgoing = outgoing[sent:]
                    write_needs_read = False
                except ssl.SSLWantWriteError:
                    write_needs_read = False
                except ssl.SSLWantReadError:
                    write_needs_read = True

    def next_packet(self):
        status, sequence, frame = self.pairing.stream_screen(self)
        if self.replies:
            return self.replies.popleft()
        if status != self.last_status:
            self.last_status = status
            if not status["sharing"] and self.video_remaining:
                self.video_remaining = b""
                self.video_current = None
            return json_packet(b"S", status)
        # The newest capture replaces earlier frames while the transport window is full.
        byte_window = min(VIDEO_WINDOW_BYTES, self.frame_byte_limit * VIDEO_WINDOW)
        can_pipeline = (
            self.video_sent and len(self.video_sent) < VIDEO_WINDOW
            and self.video_pending_bytes + len(frame) <= byte_window
            and time.monotonic() - self.video_sent[0][0] < VIDEO_ACK_BUDGET
        )
        if (not self.video_remaining and self.foreground and frame and sequence != self.last_sequence
                and (not self.video_sent or can_pipeline)):
            self.last_sequence = sequence
            self.video_current = (time.monotonic(), len(frame))
            self.video_remaining = memoryview(frame)
        if self.video_remaining:
            chunk = self.video_remaining[:VIDEO_CHUNK]
            self.video_remaining = self.video_remaining[len(chunk):]
            if self.video_remaining:
                return packet(b"V", bytes(chunk))
            self.video_pending_bytes += self.video_current[1]
            self.video_sent.append(self.video_current)
            self.video_current = None
            return packet(b"F", bytes(chunk))
        return b""

    def receive(self, data):
        self.incoming.extend(data)
        while len(self.incoming) >= HEADER.size:
            kind, size = HEADER.unpack_from(self.incoming)
            if ((kind == b"I" and not 0 < size <= INPUT_LIMIT)
                    or (kind == b"P" and size != 1)
                    or (kind == b"F" and size != 0)
                    or kind not in (b"I", b"P", b"F")):
                raise ValueError("Invalid live stream message.")
            end = HEADER.size + size
            if len(self.incoming) < end:
                return
            payload = bytes(self.incoming[HEADER.size:end])
            del self.incoming[:end]
            self.last_received = time.monotonic()
            if kind != b"F" and len(self.replies) >= 8:
                raise ValueError("Too many unacknowledged live messages.")
            if kind == b"P":
                if payload not in (b"\x00", b"\x01"):
                    raise ValueError("Invalid heartbeat.")
                self.foreground = payload == b"\x01"
                if not self.foreground:
                    self.last_sequence = -1
                self.pairing.stream_visibility(self, self.foreground)
                self.replies.append(packet(b"P", b""))
            elif kind == b"F":
                if not self.video_sent:
                    raise ValueError("Unexpected screen acknowledgement.")
                sent_at, frame_bytes = self.video_sent.popleft()
                self.video_pending_bytes -= frame_bytes
                capacity = min(VIDEO_WINDOW, VIDEO_WINDOW_BYTES // frame_bytes)
                elapsed = self.last_received - sent_at
                if elapsed > VIDEO_ACK_BUDGET:
                    # Reduce the size of future captures when old bytes are still
                    # waiting for delivery. The active JPEG must finish in order.
                    self.frame_byte_limit = max(MIN_FRAME_BYTES, min(
                        self.frame_byte_limit, int(frame_bytes * VIDEO_ACK_BUDGET / elapsed),
                    ))
                elif elapsed < VIDEO_ACK_BUDGET * 0.65 and frame_bytes <= self.frame_byte_limit:
                    self.frame_byte_limit = min(MAX_FRAME_BYTES, self.frame_byte_limit + 1000)
                target = min(400, max(MIN_FRAME_INTERVAL, round(elapsed * 1150 / capacity)))
                # An ACK for an older frame can arrive after the receiver has
                # already recovered. Limit the slowdown and recover on a fresh ACK.
                interval = min(target, self.frame_interval + 20)
                self.pairing.stream_frame_interval(self, interval)
            else:
                self.replies.append(json_packet(b"A", self.pairing.stream_input(self, payload)))
