import unittest

from quick_connect.errors import InvalidPublicHost
from quick_connect.netguard import canonical_wss, is_public_ip, parse_public_wss


class NetguardTests(unittest.TestCase):
    def test_accepts_trycloudflare(self):
        host, port, path = parse_public_wss(
            "https://random-words-abcd1234.trycloudflare.com/ws"
        )
        self.assertEqual(host, "random-words-abcd1234.trycloudflare.com")
        self.assertEqual(port, 443)
        self.assertEqual(path, "/ws")
        self.assertTrue(
            canonical_wss("https://random-words-abcd1234.trycloudflare.com/ws").startswith("wss://")
        )

    def test_rejects_placeholder_ellipsis(self):
        with self.assertRaises(InvalidPublicHost):
            parse_public_wss("wss://….trycloudflare.com/")
        with self.assertRaises(InvalidPublicHost):
            parse_public_wss("wss://...trycloudflare.com/")
        with self.assertRaises(InvalidPublicHost):
            parse_public_wss("wss://example.trycloudflare.com/")

    def test_rejects_empty(self):
        with self.assertRaises(InvalidPublicHost):
            parse_public_wss("")
        with self.assertRaises(InvalidPublicHost):
            parse_public_wss("wss://")

    def test_rejects_lan_ipv4(self):
        for url in (
            "wss://127.0.0.1/ws",
            "wss://10.0.0.5/",
            "wss://192.168.1.10:8443/",
            "wss://172.16.4.4/",
            "wss://169.254.1.1/",
            "wss://100.64.1.2/",
            "ws://192.168.0.2/",
            "http://192.168.0.2:8080/",
        ):
            with self.assertRaises(InvalidPublicHost, msg=url):
                parse_public_wss(url)

    def test_rejects_lan_names_and_ipv6(self):
        for url in (
            "wss://localhost/",
            "wss://host.docker.internal/",
            "wss://pc.local/",
            "wss://office.lan/",
            "wss://[::1]/",
            "wss://[fe80::1]/",
            "wss://[fd12:3456:789a::1]/",
        ):
            with self.assertRaises(InvalidPublicHost, msg=url):
                parse_public_wss(url)

    def test_rejects_apex_trycloudflare(self):
        with self.assertRaises(InvalidPublicHost):
            parse_public_wss("wss://trycloudflare.com/")

    def test_public_ip_helper(self):
        self.assertTrue(is_public_ip("1.1.1.1"))
        self.assertTrue(is_public_ip("8.8.8.8"))
        self.assertFalse(is_public_ip("10.1.2.3"))
        self.assertFalse(is_public_ip("192.168.0.1"))
        self.assertFalse(is_public_ip("::1"))
        self.assertFalse(is_public_ip("not-an-ip"))


if __name__ == "__main__":
    unittest.main()
