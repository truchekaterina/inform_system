from datetime import datetime, timedelta, timezone
import unittest

from src.common.delivery import acknowledgement, authentic, canonical, envelope, sign


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.card = {"event_id":"20000000-0000-4000-8000-000000000001","phrase":"пример"}
        self.request = envelope(self.card, 2, "w", self.now)
        self.keys = {"w": bytes(range(32)), "a": bytes(reversed(range(32)))}

    def test_request(self):
        mac = sign(self.request, self.keys["w"])
        self.assertTrue(authentic(self.request, mac, self.keys, self.now + timedelta(seconds=60)))
        self.assertFalse(authentic(self.request, mac, self.keys, self.now + timedelta(seconds=61)))
        for field in ("attempt_no", "event_id", "payload_hash", "method", "path", "purpose"):
            self.assertFalse(authentic(dict(self.request, **{field:"other"}), mac, self.keys, self.now))

    def test_ack(self):
        ack = acknowledgement(self.request, "a", self.now, self.now, 1, 200)
        mac = sign(ack, self.keys["a"])
        self.assertTrue(authentic(ack, mac, self.keys, self.now))
        for field in ("http_status", "attempt_no", "accepted_attempt"):
            self.assertFalse(authentic(dict(ack, **{field:999}), mac, self.keys, self.now))
        self.assertFalse(authentic(ack, mac, {"w":self.keys["w"]}, self.now))

    def test_canonical(self):
        self.assertEqual(canonical({"z":2,"a":"я"}), '{"a":"я","z":2}'.encode())
