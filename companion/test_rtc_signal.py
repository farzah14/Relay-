import json
import unittest
from rtc_signal import MAX_SIGNALS, RtcSignals
from server import Pairing, Rejected
from live_stream import LiveStream, packet


GEN = 'a' * 32
SDP = 'v=0\r\na=fingerprint:sha-256 ' + ':'.join(['AA'] * 32) + '\r\n'


def signal(kind, generation=GEN):
    body = {'type': kind, 'sdp': SDP} if kind in ('offer', 'answer') else {}
    return {'generation': generation, 'type': kind, 'body': body}


class RtcSignalTests(unittest.TestCase):
    def test_offer_answer_are_isolated_by_direction_and_generation(self):
        rtc = RtcSignals()
        rtc.send(signal('offer'))
        self.assertEqual(rtc.take(phone=True)['type'], 'offer')
        rtc.send(signal('answer'), phone=True)
        self.assertEqual(rtc.drain_browser()[0]['type'], 'answer')
        with self.assertRaises(ValueError):
            rtc.send(signal('answer'), phone=True)
        rtc.send(signal('offer', 'b' * 32))
        with self.assertRaises(ValueError):
            rtc.send(signal('ready'), phone=True)
        rtc.clear()
        self.assertIsNone(rtc.take(phone=True))
        with self.assertRaises(ValueError):
            rtc.send(signal('ready', 'b' * 32), phone=True)

    def test_queue_is_bounded_and_input_dictionary_is_copied(self):
        rtc = RtcSignals()
        offer = signal('offer')
        rtc.send(offer)
        offer['body']['sdp'] = 'changed'
        self.assertEqual(rtc.take(phone=True)['body']['sdp'], SDP)
        for _ in range(MAX_SIGNALS):
            rtc.send(signal('ready'), phone=True)
        with self.assertRaises(ValueError):
            rtc.send(signal('ready'), phone=True)
        self.assertEqual(len(rtc.drain_browser()), MAX_SIGNALS)

    def test_untrusted_payloads_are_rejected(self):
        rtc = RtcSignals()
        for value in [None, [], {}, signal('offer', '../bad'), signal('answer')]:
            with self.assertRaises(ValueError):
                rtc.send(value)
        offer = signal('offer'); offer['body']['sdp'] = 'v=0\r\n'
        with self.assertRaises(ValueError): rtc.send(offer)
        offer = signal('offer'); offer['body']['sdp'] = SDP + 'x' * 65536
        with self.assertRaises(ValueError): rtc.send(offer)
        rtc.send(signal('offer'))
        with self.assertRaises(ValueError):
            rtc.send({'generation': GEN, 'type': 'candidate', 'body': {'candidate': [], 'sdpMid': '0'}})

    def connected(self, capable=True):
        pairing = Pairing()
        request = pairing.request(pairing.snapshot()['code'], 'RTC test', 'local')
        pairing.decide(request, True)
        token = pairing.check(request)['token']
        stream = LiveStream(None, pairing, token, None, supports_rtc=capable)
        pairing.open_stream(stream)
        key = pairing.start_screen(request)
        return pairing, stream, key

    def test_signaling_requires_active_share_and_capability(self):
        pairing, stream, key = self.connected()
        with self.assertRaises(Rejected): pairing.rtc_action('wrong', 'signal', signal('offer'))
        pairing.rtc_action(key, 'signal', signal('offer'))
        wire = stream.next_packet()
        self.assertEqual(wire[:1], b'W')
        stream.receive(packet(b'W', json.dumps(signal('answer')).encode()))
        self.assertEqual(pairing.rtc_action(key, 'events')['signals'][0]['type'], 'answer')
        pairing.stop_screen(key)
        self.assertIsNone(stream.rtc.generation)
        with self.assertRaises(Rejected): pairing.rtc_action(key, 'events')
        with self.assertRaises(ValueError): stream.receive(packet(b'W', json.dumps(signal('ready')).encode()))
        old, legacy, oldkey = self.connected(False)
        with self.assertRaises(Rejected): old.rtc_action(oldkey, 'signal', signal('offer'))
        with self.assertRaises(ValueError): legacy.receive(packet(b'W', b'{}'))

    def test_direct_input_respects_grants_foreground_and_replay(self):
        import base64
        from test_pairing import TestInputBackend
        pairing, stream, key = self.connected()
        pairing.input_backend = TestInputBackend
        pairing.publish_screen(key, base64.b64encode(b"\xff\xd8test\xff\xd9").decode())
        pairing.rtc_action(key, "signal", signal("offer"))
        pairing.rtc_from_phone(stream, signal("answer"))
        pairing.rtc_action(key, "active", {"generation": GEN, "active": True})
        import time
        pairing.set_input(key, True)
        for _ in range(100):
            if pairing.session.input_grant.state != "starting": break
            time.sleep(.001)
        grant = pairing.session.input_grant
        good = {"generation": GEN, "id": 1, "input": {"key": grant.key, "actions": [{"type": "move", "dx": 2, "dy": 3}]}}
        self.assertEqual(pairing.rtc_action(key, "input", good)["status"], 200)
        self.assertIn(("move", 2, 3), grant.backend.events)
        command = {"generation": GEN, "id": 2, "input": {"key": "wrong", "actions": [{"type": "move", "dx": 1, "dy": 1}]}}
        with self.assertRaises(Rejected) as error:
            pairing.rtc_action(key, "input", command)
        self.assertEqual(error.exception.status, 403)
        with self.assertRaises(Rejected) as error:
            pairing.rtc_action(key, "input", command)
        self.assertEqual(error.exception.status, 400)
        stream.foreground = False
        command["id"] = 3
        with self.assertRaises(Rejected): pairing.rtc_action(key, "input", command)
        stream.foreground = True
        command["input"] = []
        with self.assertRaises(Rejected) as error: pairing.rtc_action(key, "input", command)
        self.assertEqual(error.exception.status, 400)
        dragging = {"generation": GEN, "id": 4, "input": {"key": grant.key, "actions": [{"type": "drag-start"}]}}
        pairing.rtc_action(key, "input", dragging)
        self.assertIsNotNone(grant.held_until)
        pairing.rtc_action(key, "active", {"generation": GEN, "active": False})
        self.assertIsNone(grant.held_until)
        self.assertIn(("button", "left", False), grant.backend.events)
        self.assertFalse(stream.rtc.direct)
        self.assertTrue(stream.keyframe_requested or stream.codec == "jpeg")

    def test_disconnect_invalidates_phone_signaling(self):
        pairing, stream, key = self.connected()
        pairing.rtc_action(key, 'signal', signal('offer'))
        pairing.disconnect()
        self.assertIsNone(stream.rtc.generation)
        with self.assertRaises(Rejected): pairing.rtc_from_phone(stream, signal('answer'))
