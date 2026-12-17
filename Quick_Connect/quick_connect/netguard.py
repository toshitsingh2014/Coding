"""Reject private/LAN/placeholder hosts. Internet-only connect."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlparse, urlunparse

from .errors import InvalidPublicHost

PLACEHOLDER_MARKERS = (
    "…",
    "...",
    "your-tunnel",
    "example.trycloudflare.com",
    "xxxx.trycloudflare.com",
    "<tunnel>",
    "placeholder",
)

# cloudflared quick tunnels look like words-words-hash.trycloudflare.com
TRYCLOUDFLARE_HOST = re.compile(
    r"^(?=.{1,253}$)(?!-)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.(?!-)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$",
    re.IGNORECASE,
)

LOCAL_NAMES = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "host.docker.internal",
    "gateway",
    "router",
    "computer",
    "pc",
}


def _is_private_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast:
        return True
    if ip.is_unspecified or ip.is_reserved or ip.is_multicast:
        return True
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return _is_private_ip(ip.ipv4_mapped)
    if isinstance(ip, ipaddress.IPv4Address):
        # Carrier-grade NAT 100.64.0.0/10
        if ip in ipaddress.ip_network("100.64.0.0/10"):
            return True
        if ip in ipaddress.ip_network("192.0.0.0/24"):
            return True
        if ip in ipaddress.ip_network("192.0.2.0/24"):
            return True
        if ip in ipaddress.ip_network("198.51.100.0/24"):
            return True
        if ip in ipaddress.ip_network("203.0.113.0/24"):
            return True
    return False


def parse_ip(value: str):
    text = (value or "").strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def is_public_ip(value: str) -> bool:
    ip = parse_ip(value)
    if ip is None:
        return False
    return not _is_private_ip(ip)


def reject_private_ip(value: str, *, what: str = "address") -> str:
    ip = parse_ip(value)
    if ip is None:
        raise InvalidPublicHost(f"{what} is not an IP address: {value!r}")
    if _is_private_ip(ip):
        raise InvalidPublicHost(
            f"{what} {ip} is a private/LAN address. Internet connect does not use LAN."
        )
    return str(ip)


def _looks_like_placeholder(host: str) -> bool:
    lowered = host.lower()
    if not host or host in LOCAL_NAMES:
        return True
    if any(marker in lowered for marker in PLACEHOLDER_MARKERS):
        return True
    if lowered in {"trycloudflare.com", "www.trycloudflare.com"}:
        return True
    if lowered.endswith(".local") or lowered.endswith(".lan") or lowered.endswith(".internal"):
        return True
    if lowered.endswith(".localhost"):
        return True
    # Truncated / ellipsis-style labels
    if "xn--" not in lowered and any(ord(ch) > 127 for ch in host):
        return True
    return False


def normalize_hostname(host: str) -> str:
    raw = (host or "").strip().strip(".").lower()
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    if not raw:
        raise InvalidPublicHost("Looked-up address is missing a hostname.")
    if _looks_like_placeholder(raw):
        raise InvalidPublicHost(
            f"Looked-up hostname {host!r} is a placeholder or LAN name, not a public internet host."
        )
    ip = parse_ip(raw)
    if ip is not None:
        reject_private_ip(raw, what="hostname")
        return str(ip)
    if not TRYCLOUDFLARE_HOST.match(raw):
        raise InvalidPublicHost(
            f"Looked-up hostname {host!r} is not a valid public DNS name."
        )
    return raw


def https_to_wss(url: str) -> str:
    parsed = urlparse((url or "").strip())
    scheme = parsed.scheme.lower()
    if scheme in {"http", "ws"}:
        raise InvalidPublicHost(
            "Internet connect requires a TLS public URL (https/wss), not a plain http/ws LAN URL."
        )
    if scheme == "https":
        parsed = parsed._replace(scheme="wss")
    elif scheme != "wss":
        raise InvalidPublicHost(f"Unsupported URL scheme {parsed.scheme!r}.")
    return urlunparse(parsed)


def parse_public_wss(url: str) -> tuple[str, int, str]:
    """Return (hostname, port, path) for a public wss URL. Raises InvalidPublicHost."""
    text = (url or "").strip()
    if not text:
        raise InvalidPublicHost("No internet address was published for this session.")
    lowered = text.lower()
    if any(marker in lowered for marker in PLACEHOLDER_MARKERS):
        raise InvalidPublicHost(
            "Published address is a placeholder (not a real Cloudflare tunnel URL)."
        )
    if lowered.startswith("https://") or lowered.startswith("http://"):
        text = https_to_wss(text)
    parsed = urlparse(text)
    if parsed.scheme.lower() != "wss":
        raise InvalidPublicHost(
            f"Published address must be a wss:// public URL, got {parsed.scheme!r}."
        )
    host = normalize_hostname(parsed.hostname or "")
    port = parsed.port or 443
    if port <= 0 or port > 65535:
        raise InvalidPublicHost(f"Invalid port {port}.")
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    # Reconstruct a canonical URL so callers never see junk.
    return host, port, path


def canonical_wss(url: str) -> str:
    host, port, path = parse_public_wss(url)
    netloc = f"{host}:{port}" if port != 443 else host
    if parse_ip(host) is not None and ":" in host:
        netloc = f"[{host}]:{port}" if port != 443 else f"[{host}]"
    return urlunparse(("wss", netloc, path or "/", "", "", ""))
