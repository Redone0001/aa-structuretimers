"""Discord messages waiting in Redis can outlive a worker upgrade."""

import json
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from structuretimers.webhook_queue import decode_datetime, encode_datetime


class WebhookQueueTests(TestCase):
    def test_legacy_utc_message(self):
        old = {
            "__type__": "datetime",
            "tz": ["UTC", None],
            "year": 2025,
            "month": 8,
            "day": 10,
            "hour": 11,
            "minute": 30,
            "second": 1,
            "microsecond": 42,
        }
        stamp = datetime(2025, 8, 10, 11, 30, 1, 42, tzinfo=timezone.utc)
        self.assertEqual(decode_datetime(old), stamp)
        self.assertEqual(encode_datetime(stamp), old)

    def test_embedded_timestamps_and_other_fields_round_trip(self):
        for zone in (None, timezone.utc, timezone(timedelta(hours=-4))):
            with self.subTest(zone=zone):
                message = {
                    "embed": {"timestamp": datetime(2025, 8, 10, tzinfo=zone)},
                    "text": "Ping",
                }
                raw = json.dumps(message, default=encode_datetime)
                self.assertEqual(json.loads(raw, object_hook=decode_datetime), message)
