"""Resolve public hostnames without relying on a poisoned system DNS cache.

Windows Errno 11001 (WSAHOST_NOT_FOUND) means getaddrinfo could not resolve
the looked-up host. Viewer therefore:

1. Validates the hostname (no LAN / placeholder).
2. Tries system DNS.
3. Falls back to DNS-over-HTTPS / DNS-over-UDP against IP-literal resolvers
   (never by hostname, so the resolver itself cannot 11001).
4. Drops private/LAN answers.
5. Connects to a remaining public IP with SNI = original hostname.

Host-side publishing must not query a recursive resolver the instant
cloudflared prints the URL: that NXDOMAIN is cached (trycloudflare SOA
minimum is 60s) and is exactly how guests later 11001. We wait, then poll
Cloudflare's authoritative nameservers over UDP.
"""

from __future__ import annotations

import json
import os
import random
import socket
import ssl
import struct
import time
import urllib.error
import urllib.request
from typing import Iterable

from .errors import DnsResolutionError, InvalidPublicHost
from .netguard import is_public_ip, normalize_hostname, parse_ip

DOH_ENDPOINTS = (
    "https://1.1.1.1/dns-query",
    "https://1.0.0.1/dns-query",
)
RECURSIVE_DNS_IPS = ("1.1.1.1", "1.0.0.1", "8.8.8.8")
# Stable Cloudflare NS names; resolved once, then queried authoritatively.
CLOUDFLARE_NS_NAMES = (
    "kevin.ns.cloudflare.com",
    "ns3.cloudflare.com",
    "ns4.cloudflare.com",
)
QTYPE_A = 1
QTYPE_NS = 2
QTYPE_CNAME = 5
QTYPE_AAAA = 28
QUERY_TYPES = (QTYPE_A, QTYPE_AAAA)


def _encode_name(name: str) -> bytes:
    out = bytearray()
    for label in name.strip(".").split("."):
        raw = label.encode("idna")
        if len(raw) > 63:
            raise ValueError("label too long")
        out.append(len(raw))
        out.extend(raw)
    out.append(0)
    return bytes(out)


def _read_name(buf: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    jumped = False
    end = offset
    hops = 0
    while True:
        if offset >= len(buf):
            break
        length = buf[offset]
        if length == 0:
            if not jumped:
                end = offset + 1
            break
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(buf):
                break
            pointer = ((length & 0x3F) << 8) | buf[offset + 1]
            if not jumped:
                end = offset + 2
            offset = pointer
            jumped = True
            hops += 1
            if hops > 10:
                break
            continue
        offset += 1
        labels.append(buf[offset : offset + length].decode("ascii", "replace"))
        offset += length
        if not jumped:
            end = offset
    return ".".join(labels).lower(), end


def _build_query(name: str, qtype: int) -> bytes:
    tid = random.randint(0, 65535)
    header = struct.pack("!HHHHHH", tid, 0x0100, 1, 0, 0, 0)
    return header + _encode_name(name) + struct.pack("!HH", qtype, 1)


def _parse_answers(buf: bytes, qtype: int) -> list[str]:
    if len(buf) < 12:
        return []
    _tid, flags, qd, an, ns, ar = struct.unpack("!HHHHHH", buf[:12])
    if flags & 0x000F == 3:  # NXDOMAIN
        return []
    offset = 12
    for _ in range(qd):
        _name, offset = _read_name(buf, offset)
        offset += 4
    found: list[str] = []
    records = an + ns + ar
    for _ in range(records):
        _name, offset = _read_name(buf, offset)
        if offset + 10 > len(buf):
            break
        rtype, _rclass, _ttl, rdlen = struct.unpack("!HHIH", buf[offset : offset + 10])
        offset += 10
        rdata = buf[offset : offset + rdlen]
        offset += rdlen
        if rtype == QTYPE_A and rdlen == 4:
            found.append(socket.inet_ntoa(rdata))
        elif rtype == QTYPE_AAAA and rdlen == 16:
            found.append(socket.inet_ntop(socket.AF_INET6, rdata))
        elif rtype == QTYPE_CNAME:
            cname, _ = _read_name(buf, offset - rdlen)
            if cname:
                found.append("cname:" + cname)
        elif rtype == QTYPE_NS:
            nsname, _ = _read_name(buf, offset - rdlen)
            if nsname:
                found.append("ns:" + nsname)
    if qtype == QTYPE_A:
        return [x for x in found if not x.startswith("cname:") and not x.startswith("ns:") and ":" not in x]
    if qtype == QTYPE_AAAA:
        return [x for x in found if not x.startswith("cname:") and not x.startswith("ns:") and ":" in x]
    if qtype == QTYPE_NS:
        return [x[3:] for x in found if x.startswith("ns:")]
    return [x for x in found if not x.startswith(("cname:", "ns:"))]


def udp_dns_query(server_ip: str, name: str, qtype: int, timeout: float = 3.0) -> list[str]:
    packet = _build_query(name, qtype)
    family = socket.AF_INET6 if ":" in server_ip else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(packet, (server_ip, 53))
        buf, _addr = sock.recvfrom(4096)
    except OSError:
        return []
    finally:
        sock.close()
    return _parse_answers(buf, qtype)


def _doh_lookup(hostname: str, qtype: int, endpoint: str, timeout: float) -> list[str]:
    from urllib.parse import quote

    url = f"{endpoint}?name={quote(hostname)}&type={qtype}"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/dns-json",
            "User-Agent": "QuickConnect/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return []
    if int(payload.get("Status") or 0) == 3:
        return []
    answers = payload.get("Answer") or []
    out: list[str] = []
    for ans in answers:
        atype = int(ans.get("type") or 0)
        data = str(ans.get("data") or "").strip().rstrip(".")
        if not data:
            continue
        if atype in {QTYPE_A, QTYPE_AAAA} and is_public_ip(data):
            out.append(data)
        elif atype == qtype and is_public_ip(data):
            out.append(data)
    return out


def _collect_public(addrs: Iterable[str]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for addr in addrs:
        if addr.startswith(("cname:", "ns:")):
            continue
        if addr in seen or not is_public_ip(addr):
            continue
        seen.add(addr)
        found.append(addr)
    found.sort(key=lambda a: 0 if ":" not in a else 1)
    return found


def _cloudflare_ns_ips() -> list[str]:
    ips: list[str] = []
    for ns_name in CLOUDFLARE_NS_NAMES:
        for resolver in RECURSIVE_DNS_IPS:
            ips.extend(udp_dns_query(resolver, ns_name, QTYPE_A, timeout=3.0))
            if ips:
                break
        if ips:
            break
    return _collect_public(ips)


def authoritative_resolve(hostname: str) -> list[str]:
    """Ask Cloudflare NS directly so a recursive NXDOMAIN cache cannot hide a new tunnel."""
    host = normalize_hostname(hostname)
    ns_ips = _cloudflare_ns_ips()
    targets = ns_ips or list(RECURSIVE_DNS_IPS)
    found: list[str] = []
    for ns_ip in targets:
        for qtype in QUERY_TYPES:
            found.extend(udp_dns_query(ns_ip, host, qtype, timeout=3.0))
        pub = _collect_public(found)
        if pub:
            return pub
    return _collect_public(found)


def doh_resolve(hostname: str, timeout: float = 5.0) -> list[str]:
    host = normalize_hostname(hostname)
    ip = parse_ip(host)
    if ip is not None:
        if not is_public_ip(host):
            raise InvalidPublicHost(f"{host} is not a public internet address.")
        return [host]
    found: list[str] = []
    for qtype in QUERY_TYPES:
        for endpoint in DOH_ENDPOINTS:
            found.extend(_doh_lookup(host, qtype, endpoint, timeout))
        pub = _collect_public(found)
        if pub and qtype == QTYPE_A:
            return pub
    # UDP recursive as extra path (8.8.8.8 JSON DoH is not supported).
    for resolver in RECURSIVE_DNS_IPS:
        for qtype in QUERY_TYPES:
            found.extend(udp_dns_query(resolver, host, qtype, timeout=timeout))
        pub = _collect_public(found)
        if pub:
            return pub
    return _collect_public(found)


def system_resolve(hostname: str) -> list[str]:
    host = normalize_hostname(hostname)
    ip = parse_ip(host)
    if ip is not None:
        return [host] if is_public_ip(host) else []
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for info in infos:
        addr = info[4][0]
        if addr in seen:
            continue
        if not is_public_ip(addr):
            continue
        seen.add(addr)
        found.append(addr)
    found.sort(key=lambda a: 0 if ":" not in a else 1)
    return found


def trycloudflare_apex_ips(timeout: float = 5.0) -> list[str]:
    """Anycast IPs for trycloudflare.com (the apex resolves even when a new
    subdomain is NXDOMAIN / Windows 11001). Used with SNI = tunnel hostname.

    Does not go through normalize_hostname(), which rejects the apex as a
    placeholder when used as a session URL.
    """
    try:
        infos = socket.getaddrinfo("trycloudflare.com", 443, type=socket.SOCK_STREAM)
        ips = _collect_public(info[4][0] for info in infos)
        if ips:
            return ips
    except socket.gaierror:
        pass
    found: list[str] = []
    for resolver in RECURSIVE_DNS_IPS:
        found.extend(udp_dns_query(resolver, "trycloudflare.com", QTYPE_A, timeout=timeout))
        found.extend(udp_dns_query(resolver, "trycloudflare.com", QTYPE_AAAA, timeout=timeout))
        pub = _collect_public(found)
        if pub:
            return pub
    return _collect_public(found)


def resolve_public_ips(hostname: str, timeout: float = 5.0) -> list[str]:
    """Public IPs for hostname: system DNS, then UDP/DoH, then authoritative NS.

    For *.trycloudflare.com, fall back to the apex anycast IPs so a poisoned
    or empty subdomain lookup (Windows 11001) still has somewhere public to
    connect with SNI = the tunnel hostname.
    """
    host = normalize_hostname(hostname)
    for resolver in (system_resolve, doh_resolve):
        try:
            ips = resolver(host) if resolver is system_resolve else doh_resolve(host, timeout=timeout)
        except InvalidPublicHost:
            raise
        except Exception:
            ips = []
        if ips:
            return ips
    if host.endswith(".trycloudflare.com") and host not in {
        "trycloudflare.com",
        "www.trycloudflare.com",
        "example.trycloudflare.com",
    }:
        apex = trycloudflare_apex_ips(timeout=timeout)
        if apex:
            return apex
    try:
        auth = authoritative_resolve(host)
    except Exception:
        auth = []
    return auth


def require_public_ips(hostname: str, timeout: float = 5.0) -> list[str]:
    ips = resolve_public_ips(hostname, timeout=timeout)
    if not ips:
        raise DnsResolutionError(
            f"Cannot resolve public internet address for {hostname}. "
            "The host must publish a live Cloudflare tunnel URL; "
            "placeholders and LAN names are rejected."
        )
    return ips


def origin_is_live(hostname: str, ips: list[str], timeout: float = 8.0) -> bool:
    """TLS GET to origin using given IPs + SNI. Reject Cloudflare 530/1033."""
    host = normalize_hostname(hostname)
    ctx = ssl.create_default_context()
    for ip in ips:
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect((ip, 443))
            ssock = ctx.wrap_socket(sock, server_hostname=host)
            ssock.sendall(
                f"GET / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\nUser-Agent: QuickConnect/1.0\r\n\r\n".encode()
            )
            data = ssock.recv(128)
            ssock.close()
        except OSError:
            try:
                sock.close()
            except OSError:
                pass
            continue
        except Exception:
            continue
        head = data.decode("iso-8859-1", "replace").split("\r\n", 1)[0]
        if " 530 " in f" {head} " or head.endswith("530") or " 1033 " in f" {head} ":
            continue
        if head.startswith("HTTP/"):
            return True
    return False


def wait_until_resolves(hostname: str, *, attempts: int = 12, delay: float = 2.0) -> list[str]:
    """Host-side gate: publish only after the tunnel hostname is actually reachable.

    Sleep before the first recursive query so we do not plant an NXDOMAIN in
    resolvers the moment cloudflared prints the URL. Require a live TLS origin,
    not merely anycast IPs for trycloudflare.com (those exist while the
    subdomain is still NXDOMAIN / HTTP 530).
    """
    host = normalize_hostname(hostname)
    time.sleep(float(os.environ.get("QUICK_CONNECT_DNS_INITIAL_WAIT", "6")))
    last: list[str] = []
    for _ in range(attempts):
        last = authoritative_resolve(host) or doh_resolve(host, timeout=4.0) or system_resolve(host)
        if last and origin_is_live(host, last):
            return last
        time.sleep(delay)
    raise DnsResolutionError(
        f"Tunnel hostname {host} did not become a reachable public internet address in time."
    )


def gaierror_is_nxdomain(exc: BaseException) -> bool:
    if isinstance(exc, socket.gaierror):
        winerr = getattr(exc, "winerror", None)
        if winerr == 11001:
            return True
        if exc.errno in {
            getattr(socket, "EAI_NONAME", -2),
            getattr(socket, "EAI_NODATA", -5),
            getattr(socket, "EAI_AGAIN", -3),
            11001,
            8,
            -2,
            -5,
        }:
            return True
    if isinstance(exc, OSError) and getattr(exc, "winerror", None) == 11001:
        return True
    text = str(exc).lower()
    return "11001" in text or "getaddrinfo failed" in text or "name or service not known" in text


def open_tls_to_public_host(
    hostname: str,
    port: int = 443,
    *,
    timeout: float = 20.0,
    ssl_ctx: ssl.SSLContext | None = None,
) -> ssl.SSLSocket:
    """TCP+TLS to a public host, using DoH IPs when system getaddrinfo fails."""
    host = normalize_hostname(hostname)
    ips = require_public_ips(host)
    ctx = ssl_ctx or ssl.create_default_context()
    last_err: BaseException | None = None
    for ip in ips:
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect((ip, port))
            ssock = ctx.wrap_socket(sock, server_hostname=host)
            ssock.settimeout(timeout)
            return ssock
        except BaseException as exc:
            last_err = exc
            try:
                sock.close()
            except OSError:
                pass
    raise DnsResolutionError(
        f"TLS connect to {host} failed after resolving {ips}: {last_err}"
    )


def iter_unique(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        out.append(value)
    return out
