"""Frame and control multiplexing inside the paired TLS connection."""

import json
import select
import socket
import ssl
import struct
import threading
import time
from collections import deque
from rtc_signal import RtcSignals, MAX_SIGNAL_BYTES


UPGRADE = "relay-stream/1"
HEADER = struct.Struct("!cI")
H264_HEADER = struct.Struct("!BHH")
INPUT_LIMIT = 6144
VIDEO_CHUNK = 4096
H264_CHUNK = 16384
VIDEO_WINDOW = 2
VIDEO_WINDOW_BYTES = 64_000
H264_WINDOW = 4
H264_WINDOW_BYTES = 96_000
H264_QUEUE_MAX = 6
MIN_FRAME_BYTES = 8_000
INITIAL_FRAME_BYTES = 32_000
MAX_FRAME_BYTES = 70_500
MIN_BITRATE = 350_000
INITIAL_BITRATE = 1_200_000
MAX_BITRATE = 2_500_000
VIDEO_ACK_BUDGET = 0.140
MIN_FRAME_INTERVAL = 33
POLL_SECONDS = 0.200
IDLE_SECONDS = 16


def packet(kind, payload):
    return HEADER.pack(kind, len(payload)) + payload


def json_packet(kind, value):
    return packet(kind, json.dumps(value, separators=(",", ":")).encode())


class LiveStream:
    def __init__(self, connection, pairing, token, scope, supports_h264=False, supports_rtc=False):
        self.connection = connection
        self.pairing = pairing
        self.token = token
        self.scope = scope
        self.supports_rtc = supports_rtc
        self.rtc = RtcSignals()
        self.codec = "h264" if supports_h264 else "jpeg"
        self.foreground = True
        self.last_received = time.monotonic()
        self.video_sent = deque()
        self.video_sent_codecs = deque()
        self.video_pending_bytes = 0
        self.video_current = None
        self.video_remaining = b""
        self.video_is_h264 = False
        self.frame_interval = MIN_FRAME_INTERVAL
        self.frame_byte_limit = INITIAL_FRAME_BYTES
        self.target_bitrate = INITIAL_BITRATE
        self.keyframe_requested = supports_h264
        self.waiting_for_keyframe = supports_h264
        self.h264_queue = deque()
        self._h264_lock = threading.Lock()
        self._wake_lock = threading.Lock()
        self._wake_w = None
        self._dirty = True
        self.last_status = None
        self.last_sequence = -1
        self.incoming = bytearray()
        self.replies = deque()

    def notify(self):
        self._dirty = True
        with self._wake_lock:
            if self._wake_w is not None:
                try:
                    self._wake_w.send(b"\x00")
                except OSError:
                    pass

    def enqueue_h264(self, keyframe, width, height, data):
        with self._h264_lock:
            if self.codec != "h264":
                return
            payload = H264_HEADER.pack(1 if keyframe else 0, width, height) + data
            if keyframe:
                self.h264_queue.clear()
                self.waiting_for_keyframe = False
            elif self.waiting_for_keyframe:
                return
            elif len(self.h264_queue) >= H264_QUEUE_MAX:
                self.h264_queue.clear()
                self.waiting_for_keyframe = True
                self.keyframe_requested = True
                return
            self.h264_queue.append(payload)
        self.notify()

    def consume_keyframe_request(self):
        with self._h264_lock:
            needed = self.keyframe_requested
            self.keyframe_requested = False
            return needed

    def _clear_h264(self, request_keyframe):
        with self._h264_lock:
            self.h264_queue.clear()
            self.waiting_for_keyframe = request_keyframe and self.codec == "h264"
            self.keyframe_requested = request_keyframe and self.codec == "h264"

    def run(self):
        # One owner calls OpenSSL for both directions. A partial frame write
        # leaves the read direction available for incoming pointer actions.
        self.connection.setblocking(False)
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        wake_r, wake_w = socket.socketpair()
        wake_r.setblocking(False)
        wake_w.setblocking(False)
        with self._wake_lock:
            self._wake_w = wake_w
        outgoing = memoryview(b"")
        read_needs_write = write_needs_read = False
        try:
            while True:
                now = time.monotonic()
                oldest_frame = self.video_sent[0] if self.video_sent else self.video_current
                if self.foreground and (now - self.last_received >= IDLE_SECONDS
                                        or oldest_frame and now - oldest_frame[0] >= IDLE_SECONDS):
                    return
                if not outgoing:
                    batch = bytearray()
                    while len(batch) < 16384:
                        chunk = self.next_packet()
                        if not chunk:
                            break
                        batch.extend(chunk)
                        if self.replies:
                            break
                    if batch:
                        outgoing = memoryview(batch)
                reads, writes, _ = select.select(
                    [self.connection, wake_r],
                    [self.connection] if read_needs_write or (outgoing and not write_needs_read) else [],
                    [], POLL_SECONDS if not self.connection.pending() else 0,
                )
                if wake_r in reads:
                    try:
                        while wake_r.recv(1024):
                            pass
                    except OSError:
                        pass
                readable = (self.connection in reads) or bool(self.connection.pending())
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
        finally:
            with self._wake_lock:
                self._wake_w = None
            for sock in (wake_r, wake_w):
                try:
                    sock.close()
                except OSError:
                    pass

    def next_packet(self):
        if self.supports_rtc:
            signal = self.rtc.take(phone=True)
            if signal is not None:
                return json_packet(b"W", signal)
        if self.replies:
            return self.replies.popleft()
        check_screen = self._dirty or self.last_status is None or not self.video_remaining or self.connection is None
        status = self.last_status
        sequence = self.last_sequence
        frame = b""
        if check_screen:
            self._dirty = False
            status, sequence, frame = self.pairing.stream_screen(self)
        if status != self.last_status:
            self.last_status = status
            if not status["sharing"]:
                if self.video_remaining:
                    self.video_remaining = b""
                    self.video_current = None
                self._clear_h264(request_keyframe=True)
            return json_packet(b"S", status)
        if not self.video_remaining and self.foreground and not self.rtc.direct and status and status["sharing"]:
            if self.codec == "h264":
                can_pipeline = (
                    not self.video_sent
                    or (len(self.video_sent) < H264_WINDOW
                        and self.video_pending_bytes < H264_WINDOW_BYTES
                        and time.monotonic() - self.video_sent[0][0] < VIDEO_ACK_BUDGET)
                )
                if can_pipeline:
                    payload = None
                    with self._h264_lock:
                        if self.h264_queue:
                            payload = self.h264_queue.popleft()
                    if payload is not None:
                        self.video_current = (time.monotonic(), len(payload))
                        self.video_remaining = memoryview(payload)
                        self.video_is_h264 = True
            else:
                # The newest capture replaces earlier frames while the transport window is full.
                byte_window = min(VIDEO_WINDOW_BYTES, self.frame_byte_limit * VIDEO_WINDOW)
                can_pipeline = (
                    self.video_sent and len(self.video_sent) < VIDEO_WINDOW
                    and self.video_pending_bytes + len(frame) <= byte_window
                    and time.monotonic() - self.video_sent[0][0] < VIDEO_ACK_BUDGET
                )
                if frame and sequence != self.last_sequence and (not self.video_sent or can_pipeline):
                    self.last_sequence = sequence
                    self.video_current = (time.monotonic(), len(frame))
                    self.video_remaining = memoryview(frame)
                    self.video_is_h264 = False
        if self.video_remaining:
            chunk_limit = H264_CHUNK if self.video_is_h264 else VIDEO_CHUNK
            chunk = self.video_remaining[:chunk_limit]
            self.video_remaining = self.video_remaining[len(chunk):]
            if self.video_remaining:
                return packet(b"H" if self.video_is_h264 else b"V", bytes(chunk))
            self.video_pending_bytes += self.video_current[1]
            self.video_sent.append(self.video_current)
            self.video_sent_codecs.append(self.video_is_h264)
            self.video_current = None
            return packet(b"E" if self.video_is_h264 else b"F", bytes(chunk))
        return b""

    def receive(self, data):
        self.incoming.extend(data)
        while len(self.incoming) >= HEADER.size:
            kind, size = HEADER.unpack_from(self.incoming)
            if ((kind == b"I" and not 0 < size <= INPUT_LIMIT)
                    or (kind in (b"P", b"C") and size != 1)
                    or (kind in (b"F", b"R") and size != 0)
                    or (kind == b"W" and (not self.supports_rtc or not 0 < size <= MAX_SIGNAL_BYTES))
                    or kind not in (b"I", b"P", b"F", b"R", b"C", b"W")):
                raise ValueError("Invalid live stream message.")
            end = HEADER.size + size
            if len(self.incoming) < end:
                return
            payload = bytes(self.incoming[HEADER.size:end])
            del self.incoming[:end]
            self.last_received = time.monotonic()
            if kind not in (b"F", b"R", b"C") and len(self.replies) >= 8:
                raise ValueError("Too many unacknowledged live messages.")
            if kind == b"W":
                self.pairing.rtc_from_phone(self, json.loads(payload))
            elif kind == b"P":
                if payload not in (b"\x00", b"\x01"):
                    raise ValueError("Invalid heartbeat.")
                self.foreground = payload == b"\x01"
                if not self.foreground:
                    self.last_sequence = -1
                    self._clear_h264(request_keyframe=False)
                else:
                    self._clear_h264(request_keyframe=True)
                self.pairing.stream_visibility(self, self.foreground)
                self.replies.append(packet(b"P", b""))
            elif kind == b"R":
                self._clear_h264(request_keyframe=True)
            elif kind == b"C":
                if payload != b"\x00":
                    raise ValueError("Invalid codec control message.")
                self.codec = "jpeg"
                self._clear_h264(request_keyframe=False)
                if self.video_is_h264:
                    self.video_remaining = b""
                    self.video_current = None
                self.last_sequence = -1
                self._dirty = True
            elif kind == b"F":
                if not self.video_sent:
                    raise ValueError("Unexpected screen acknowledgement.")
                sent_at, frame_bytes = self.video_sent.popleft()
                was_h264 = self.video_sent_codecs.popleft()
                self.video_pending_bytes -= frame_bytes
                elapsed = self.last_received - sent_at
                if was_h264:
                    if elapsed > VIDEO_ACK_BUDGET:
                        self.target_bitrate = max(MIN_BITRATE, min(
                            self.target_bitrate, int(self.target_bitrate * VIDEO_ACK_BUDGET / elapsed),
                        ))
                    elif elapsed < VIDEO_ACK_BUDGET * 0.65:
                        self.target_bitrate = min(MAX_BITRATE, self.target_bitrate + 100_000)
                    target = min(100, max(MIN_FRAME_INTERVAL, round(elapsed * 250)))
                    self.pairing.stream_frame_interval(self, min(target, self.frame_interval + 10))
                else:
                    capacity = max(1, min(VIDEO_WINDOW, VIDEO_WINDOW_BYTES // frame_bytes))
                    if elapsed > VIDEO_ACK_BUDGET:
                        # Reduce the size of future captures when old bytes are still
                        # waiting for delivery. The active JPEG must finish in order.
                        self.frame_byte_limit = max(MIN_FRAME_BYTES, min(
                            self.frame_byte_limit, int(frame_bytes * VIDEO_ACK_BUDGET / elapsed),
                        ))
                    elif elapsed < VIDEO_ACK_BUDGET * 0.65 and frame_bytes <= self.frame_byte_limit:
                        self.frame_byte_limit = min(MAX_FRAME_BYTES, self.frame_byte_limit + 2000)
                    target = min(400, max(MIN_FRAME_INTERVAL, round(elapsed * 1150 / capacity)))
                    # An ACK for an older frame can arrive after the receiver has
                    # already recovered. Limit the slowdown and recover on a fresh ACK.
                    interval = min(target, self.frame_interval + 20)
                    self.pairing.stream_frame_interval(self, interval)
            else:
                self.replies.append(json_packet(b"A", self.pairing.stream_input(self, payload)))
