"""Live ntfy.sh publish → lookup, three times. No LAN URLs."""

import unittest
import uuid

from quick_connect.directory import lookup, lookup_until_ready, ntfy_topic, publish
from quick_connect.errors import InvalidPublicHost, SessionNotPublished
from quick_connect.protocol import new_session_id


class LiveDirectoryTests(unittest.TestCase):
    def test_publish_lookup_three_times(self):
        for attempt in range(1, 4):
            with self.subTest(attempt=attempt):
                session_id = new_session_id()
                host = f"qc-live-{uuid.uuid4().hex[:10]}.trycloudflare.com"
                wss = f"wss://{host}/"
                published = publish(session_id, wss)
                self.assertEqual(published.hostname, host)
                found = lookup_until_ready(session_id, attempts=10, delay=0.4)
                self.assertEqual(found.session_id, session_id)
                self.assertEqual(found.hostname, host)
                self.assertEqual(found.wss, wss if wss.endswith("/") else wss)
                self.assertTrue(ntfy_topic(session_id).startswith("qc"))

    def test_empty_topic_is_not_turned_into_a_hostname(self):
        with self.assertRaises(SessionNotPublished):
            lookup(new_session_id())

    def test_publish_rejects_lan(self):
        with self.assertRaises(InvalidPublicHost):
            publish(new_session_id(), "wss://192.168.1.20/")
        with self.assertRaises(InvalidPublicHost):
            publish(new_session_id(), "wss://127.0.0.1:8080/")
        with self.assertRaises(InvalidPublicHost):
            publish(new_session_id(), "wss://….trycloudflare.com/")


if __name__ == "__main__":
    unittest.main()
