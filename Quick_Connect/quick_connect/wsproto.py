"""Minimal RFC 6455 client/server over an already-connected socket.

Used so the viewer can TLS-connect to a DoH-resolved public IP while keeping
SNI/Host = the tunnel hostname (the Windows 11001 workaround).
"""

from __future__ import annotations

import base64
import hashlib
import os
import socket
import struct
from typing import BinaryIO

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocketError(Exception):
    pass


def _key() -> str:
    return base64.b64encode(os.urandom(16)).decode("ascii")


def _accept(key: str) -> str:
    digest = hashlib.sha1((key + GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _read_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise WebSocketError("connection closed")
        buf.extend(chunk)
    return bytes(buf)


def client_handshake(
    sock: socket.socket,
    *,
    host: str,
    path: str = "/",
    extra_headers: dict[str, str] | None = None,
) -> None:
    key = _key()
    headers = [
        f"GET {path or '/'} HTTP/1.1",
        f"Host: {host}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {key}",
        "Sec-WebSocket-Version: 13",
        "User-Agent: QuickConnect/1.0",
    ]
    for name, value in (extra_headers or {}).items():
        headers.append(f"{name}: {value}")
    sock.sendall(("\r\n".join(headers) + "\r\n\r\n").encode("ascii"))
    raw = b""
    while b"\r\n\r\n" not in raw:
        chunk = sock.recv(4096)
        if not chunk:
            raise WebSocketError("no handshake response")
        raw += chunk
        if len(raw) > 65536:
            raise WebSocketError("handshake too large")
    head, _rest = raw.split(b"\r\n\r\n", 1)
    status_line = head.split(b"\r\n", 1)[0].decode("ascii", "replace")
    if "101" not in status_line:
        raise WebSocketError(f"unexpected handshake status: {status_line}")
    expect = _accept(key).lower()
    headers_map = {}
    for line in head.decode("iso-8859-1").split("\r\n")[1:]:
        if ":" in line:
            name, value = line.split(":", 1)
            headers_map[name.strip().lower()] = value.strip()
    if headers_map.get("sec-websocket-accept", "").lower() != expect:
        raise WebSocketError("bad Sec-WebSocket-Accept")


def server_handshake(reader: BinaryIO, writer: BinaryIO) -> None:
    raw = b""
    while b"\r\n\r\n" not in raw:
        chunk = reader.read(1)
        if not chunk:
            raise WebSocketError("client closed during handshake")
        raw += chunk
        if len(raw) > 65536:
            raise WebSocketError("handshake too large")
    head = raw.split(b"\r\n\r\n", 1)[0].decode("iso-8859-1")
    headers_map = {}
    for line in head.split("\r\n")[1:]:
        if ":" in line:
            name, value = line.split(":", 1)
            headers_map[name.strip().lower()] = value.strip()
    key = headers_map.get("sec-websocket-key", "")
    if not key:
        writer.write(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n")
        writer.flush()
        raise WebSocketError("missing Sec-WebSocket-Key")
    accept = _accept(key)
    response = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n"
        "\r\n"
    )
    writer.write(response.encode("ascii"))
    writer.flush()


def _mask(data: bytes, mask: bytes) -> bytes:
    return bytes(b ^ mask[i % 4] for i, b in enumerate(data))


def send_text(sock: socket.socket, text: str, *, masked: bool) -> None:
    payload = text.encode("utf-8")
    header = bytearray()
    header.append(0x81)  # FIN + text
    n = len(payload)
    mask_bit = 0x80 if masked else 0x0
    if n < 126:
        header.append(mask_bit | n)
    elif n < 65536:
        header.append(mask_bit | 126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(mask_bit | 127)
        header.extend(struct.pack("!Q", n))
    if masked:
        mask = os.urandom(4)
        header.extend(mask)
        sock.sendall(bytes(header) + _mask(payload, mask))
    else:
        sock.sendall(bytes(header) + payload)


def recv_text(sock: socket.socket) -> str:
    while True:
        header = _read_exact(sock, 2)
        b1, b2 = header[0], header[1]
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        n = b2 & 0x7F
        if n == 126:
            n = struct.unpack("!H", _read_exact(sock, 2))[0]
        elif n == 127:
            n = struct.unpack("!Q", _read_exact(sock, 8))[0]
        mask = _read_exact(sock, 4) if masked else b""
        payload = _read_exact(sock, n)
        if masked:
            payload = _mask(payload, mask)
        if opcode == 0x8:
            raise WebSocketError("closed")
        if opcode == 0x9:  # ping
            # pong
            header = bytes([0x8A, len(payload)])
            sock.sendall(header + payload)
            continue
        if opcode == 0xA:
            continue
        if opcode == 0x1:
            return payload.decode("utf-8")
        if opcode == 0x2:
            return payload.decode("utf-8", "replace")
        raise WebSocketError(f"unsupported opcode {opcode}")
