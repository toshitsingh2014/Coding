import unittest

from quick_connect.directory import (
    build_announcement,
    ntfy_topic,
    parse_announcement,
)
from quick_connect.errors import InvalidPublicHost, SessionNotPublished
from quick_connect.netguard import canonical_wss


class DirectoryUnitTests(unittest.TestCase):
    def test_topic_is_stable_and_not_raw_session_id(self):
        a = ntfy_topic("407897315")
        b = ntfy_topic("407897315")
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("qc"))
        self.assertNotIn("407897315", a)
        self.assertNotEqual(a, ntfy_topic("407897316"))

    def test_build_and_parse_roundtrip(self):
        wss = "https://alpha-beta-gamma.trycloudflare.com/"
        payload = build_announcement("407897315", wss)
        ann = parse_announcement(payload, expected_session_id="407897315")
        self.assertEqual(ann.session_id, "407897315")
        self.assertEqual(ann.wss, canonical_wss(wss))
        self.assertEqual(ann.hostname, "alpha-beta-gamma.trycloudflare.com")

    def test_parse_rejects_lan_and_placeholder(self):
        with self.assertRaises(InvalidPublicHost):
            parse_announcement(
                {"v": 1, "app": "quick-connect", "session_id": "1", "wss": "wss://192.168.1.5/"}
            )
        with self.assertRaises(InvalidPublicHost):
            parse_announcement(
                {
                    "v": 1,
                    "app": "quick-connect",
                    "session_id": "1",
                    "wss": "wss://….trycloudflare.com/",
                }
            )

    def test_wrong_session_id_rejected(self):
        payload = build_announcement("111", "wss://alpha-beta-gamma.trycloudflare.com/")
        with self.assertRaises(InvalidPublicHost):
            parse_announcement(payload, expected_session_id="222")

    def test_empty_session_id_topic(self):
        with self.assertRaises(SessionNotPublished):
            ntfy_topic("  ")


if __name__ == "__main__":
    unittest.main()
