"""Bounded WebRTC signaling state; payloads travel only inside paired TLS."""
import json
import re
import threading
from collections import deque

MAX_SIGNAL_BYTES = 65536
MAX_SIGNALS = 64


def validate(message, allowed):
    if not isinstance(message, dict) or set(message) != {'generation', 'type', 'body'}:
        raise ValueError('Invalid RTC signal.')
    generation = message['generation']
    if not isinstance(generation, str) or not re.fullmatch(r'[A-Za-z0-9_-]{32}', generation):
        raise ValueError('Invalid RTC generation.')
    kind, body = message['type'], message['body']
    if not isinstance(kind, str) or kind not in allowed or not isinstance(body, dict):
        raise ValueError('Invalid RTC signal type.')
    if len(json.dumps(message, separators=(',', ':')).encode()) > MAX_SIGNAL_BYTES:
        raise ValueError('RTC signal too large.')
    if kind in ('offer', 'answer'):
        if set(body) != {'type', 'sdp'} or body['type'] != kind or not isinstance(body['sdp'], str):
            raise ValueError('Invalid RTC description.')
        if not body['sdp'].startswith('v=0\r\n') or 'a=fingerprint:sha-256 ' not in body['sdp']:
            raise ValueError('RTC description requires a DTLS fingerprint.')
    elif kind == 'candidate':
        if set(body) - {'candidate', 'sdpMid', 'sdpMLineIndex', 'usernameFragment'}:
            raise ValueError('Invalid ICE candidate.')
        if not isinstance(body.get('candidate'), str) or len(body['candidate']) > 4096:
            raise ValueError('Invalid ICE candidate.')
        if body.get('sdpMid') is not None and not isinstance(body['sdpMid'], str):
            raise ValueError('Invalid ICE media ID.')
        fragment = body.get('usernameFragment')
        if fragment is not None and (not isinstance(fragment, str) or len(fragment) > 256):
            raise ValueError('Invalid ICE username fragment.')
        index = body.get('sdpMLineIndex')
        if index is not None and (type(index) is not int or not 0 <= index <= 32):
            raise ValueError('Invalid ICE media index.')
    elif body:
        raise ValueError('RTC status must have an empty body.')
    return message


class RtcSignals:
    def __init__(self):
        self.lock = threading.Lock()
        self.generation = None
        self.to_phone = deque()
        self.to_browser = deque()
        self.direct = False
        self.input_sequence = 0
        self.answered = False

    def clear(self):
        with self.lock:
            self.direct = False
            self.input_sequence = 0
            self.generation = None
            self.answered = False
            self.to_phone.clear()
            self.to_browser.clear()

    def send(self, message, phone=False):
        validate(message, {'answer', 'candidate', 'ready', 'failed'} if phone else {'offer', 'candidate', 'failed'})
        # Copy caller-owned dictionaries; queued signals must never mutate after validation.
        message = json.loads(json.dumps(message))
        with self.lock:
            if message['type'] == 'offer':
                if message['generation'] == self.generation:
                    raise ValueError('RTC offer already exists.')
                self.direct = False
                self.input_sequence = 0
                self.generation = message['generation']
                self.to_phone.clear()
                self.to_browser.clear()
                self.answered = False
            if message['generation'] != self.generation:
                raise ValueError('RTC negotiation has ended.')
            if message['type'] == 'answer':
                if self.answered:
                    raise ValueError('RTC answer already exists.')
            queue = self.to_browser if phone else self.to_phone
            if len(queue) >= MAX_SIGNALS:
                raise ValueError('RTC signaling queue is full.')
            if message['type'] == 'answer':
                self.answered = True
            queue.append(message)

    def take(self, phone=False):
        with self.lock:
            queue = self.to_phone if phone else self.to_browser
            return queue.popleft() if queue else None

    def drain_browser(self):
        with self.lock:
            values = list(self.to_browser)
            self.to_browser.clear()
            return values
