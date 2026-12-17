"""Live public tunnel + ntfy lookup + websocket connect. Run 3 times."""

from __future__ import annotations

import os
import unittest

import pytest

from quick_connect.client import close, echo, join
from quick_connect.directory import lookup_until_ready
from quick_connect.dnsutil import require_public_ips
from quick_connect.netguard import is_public_ip, parse_public_wss
from quick_connect.protocol import Credentials
from quick_connect.server import HostSession


@pytest.mark.live_tunnel
class LiveTunnelConnectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # This VM's Cloudflare quick-tunnel hostnames stay NXDOMAIN; SSH
        # localhost.run publishes a real public DNS name. Windows hosts still
        # try Cloudflare first (QUICK_CONNECT_TUNNEL=auto).
        os.environ.setdefault("QUICK_CONNECT_TUNNEL", "ssh")
        os.environ.setdefault("QUICK_CONNECT_DNS_INITIAL_WAIT", "2")

    def test_internet_share_lookup_connect_three_times(self):
        for attempt in range(1, 4):
            with self.subTest(attempt=attempt):
                self._one_cycle(attempt)

    def _one_cycle(self, attempt: int) -> None:
        creds = Credentials.generate()
        host = HostSession(creds=creds, status=lambda m: None)
        try:
            wss = host.start(wait_dns=True)
            hostname, port, _path = parse_public_wss(wss)
            self.assertTrue(
                hostname.endswith(".trycloudflare.com") or hostname.endswith(".lhr.life"),
                hostname,
            )
            self.assertEqual(port, 443)
            ips = require_public_ips(hostname)
            self.assertTrue(ips, f"attempt {attempt}: no public DNS for {hostname}")
            self.assertTrue(all(is_public_ip(ip) for ip in ips), ips)
            for ip in ips:
                self.assertFalse(ip.startswith("192.168."), ip)
                self.assertNotEqual(ip, "127.0.0.1")

            announcement = lookup_until_ready(creds.session_id, attempts=30, delay=0.4)
            self.assertEqual(announcement.hostname, hostname)
            self.assertNotIn("192.168.", announcement.wss)
            self.assertNotIn("127.0.0.1", announcement.wss)

            viewer = join(creds.session_id, creds.password)
            try:
                self.assertEqual(viewer.hostname, hostname)
                self.assertEqual(viewer.ok.get("type"), "ok")
                self.assertEqual(viewer.ok.get("mode"), "internet")
                reply = echo(viewer, f"hello-{attempt}")
                self.assertEqual(reply.get("type"), "echo")
                self.assertEqual(reply.get("data"), f"hello-{attempt}")
            finally:
                close(viewer)
        finally:
            host.stop()


if __name__ == "__main__":
    unittest.main()
