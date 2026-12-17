import unittest

from quick_connect.tunnel import parse_lhr_url, parse_trycloudflare_url


SAMPLE_LOG = """
2026-12-17T16:00:00Z INF +--------------------------------------------------------------------------------------------+
2026-12-17T16:00:00Z INF |  Your quick Tunnel has been created! Visit it at (it may take some time to be reachable):  |
2026-12-17T16:00:00Z INF |  https://quick-connect-demo-xyz987.trycloudflare.com                                        |
2026-12-17T16:00:00Z INF +--------------------------------------------------------------------------------------------+
"""


class TunnelParseTests(unittest.TestCase):
    def test_parses_cloudflared_banner(self):
        url = parse_trycloudflare_url(SAMPLE_LOG)
        self.assertEqual(url, "https://quick-connect-demo-xyz987.trycloudflare.com")

    def test_ignores_placeholder(self):
        self.assertIsNone(parse_trycloudflare_url("Visit https://….trycloudflare.com"))
        self.assertIsNone(parse_trycloudflare_url("https://example.trycloudflare.com"))
        self.assertIsNone(parse_trycloudflare_url("https://trycloudflare.com"))
        self.assertIsNone(parse_trycloudflare_url("http://192.168.1.5:8080"))

    def test_parses_localhost_run(self):
        url = parse_lhr_url(
            "cf2ce015bf101a.app.lhr.life tunneled with tls termination, https://cf2ce015bf101a.app.lhr.life"
        )
        self.assertEqual(url, "https://cf2ce015bf101a.app.lhr.life")

    def test_ignores_lan_leftovers_in_mixed_log(self):
        text = "local http://127.0.0.1:7244\nhttps://good-name-here.trycloudflare.com\n"
        self.assertEqual(parse_trycloudflare_url(text), "https://good-name-here.trycloudflare.com")


if __name__ == "__main__":
    unittest.main()
