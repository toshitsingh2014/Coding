import socket
import unittest
from unittest.mock import patch

from quick_connect.dnsutil import doh_resolve, gaierror_is_nxdomain, resolve_public_ips
from quick_connect.netguard import is_public_ip


class DnsTests(unittest.TestCase):
    def test_doh_resolves_public_hostname(self):
        ips = doh_resolve("one.one.one.one", timeout=8.0)
        self.assertTrue(ips, "DoH returned no IPs for one.one.one.one")
        self.assertTrue(all(is_public_ip(ip) for ip in ips), ips)
        self.assertTrue(any(ip in {"1.1.1.1", "1.0.0.1"} or ip.startswith("1.") for ip in ips), ips)

    def test_system_then_doh_resolves(self):
        ips = resolve_public_ips("cloudflare.com", timeout=8.0)
        self.assertTrue(ips)
        self.assertTrue(all(is_public_ip(ip) for ip in ips), ips)

    def test_getaddrinfo_11001_falls_back_to_doh(self):
        orig = socket.getaddrinfo

        def boom(host, port, *args, **kwargs):
            name = host.decode() if isinstance(host, (bytes, bytearray)) else str(host)
            # Windows 11001 is hostname NXDOMAIN; connecting to 1.1.1.1 still works.
            if name.replace(".", "").isdigit() or ":" in name:
                return orig(host, port, *args, **kwargs)
            err = socket.gaierror("[Errno 11001] getaddrinfo failed")
            err.errno = 11001
            err.winerror = 11001
            raise err

        with patch("quick_connect.dnsutil.socket.getaddrinfo", boom):
            ips = resolve_public_ips("one.one.one.one", timeout=8.0)
        self.assertTrue(ips)
        self.assertTrue(all(is_public_ip(ip) for ip in ips), ips)

    def test_trycloudflare_nxdomain_falls_back_to_apex_ips(self):
        """Dead/new subdomains must not become Windows 11001 empty lookups."""
        ips = resolve_public_ips(
            "this-name-does-not-exist-qc11001.trycloudflare.com", timeout=8.0
        )
        self.assertTrue(ips, "expected trycloudflare.com anycast fallback IPs")
        self.assertTrue(all(is_public_ip(ip) for ip in ips), ips)

    def test_gaierror_helper_detects_11001(self):
        err = socket.gaierror("[Errno 11001] getaddrinfo failed")
        err.winerror = 11001
        self.assertTrue(gaierror_is_nxdomain(err))
        self.assertTrue(gaierror_is_nxdomain(OSError("[Errno 11001] getaddrinfo failed")))


if __name__ == "__main__":
    unittest.main()
