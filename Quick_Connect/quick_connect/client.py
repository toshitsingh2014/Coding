"""Viewer: look up session ID on ntfy, then websocket-connect to a public host.

Never asks for a relay URL. Never falls back to LAN. If system DNS raises
Windows 11001 / getaddrinfo failed, resolve via DoH and connect by public IP
with SNI = the tunnel hostname.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from . import directory
from .dnsutil import gaierror_is_nxdomain, open_tls_to_public_host, require_public_ips
from .errors import AuthError, ConnectError, DnsResolutionError, InvalidPublicHost, SessionNotPublished
from .netguard import parse_public_wss
from .protocol import dumps, loads, normalize_password, normalize_session_id
from .wsproto import WebSocketError, client_handshake, recv_text, send_text


@dataclass
class ViewerSession:
    session_id: str
    wss: str
    hostname: str
    sock: object
    ok: dict


def connect_public_wss(
    wss: str,
    session_id: str,
    password: str,
    *,
    timeout: float = 20.0,
) -> ViewerSession:
    """Connect to an already-validated public wss URL (DoH fallback for 11001)."""
    sid = normalize_session_id(session_id)
    pw = normalize_password(password)
    host, port, path = parse_public_wss(wss)
    try:
        require_public_ips(host)
    except (DnsResolutionError, InvalidPublicHost) as exc:
        raise DnsResolutionError(
            "Cannot reach that computer over the internet "
            f"(DNS did not resolve a public address for {host}). {exc}"
        ) from exc

    try:
        sock = open_tls_to_public_host(host, port, timeout=timeout)
    except Exception as exc:
        if gaierror_is_nxdomain(exc):
            raise DnsResolutionError(
                "Cannot reach that computer over the internet "
                f"([Errno 11001] getaddrinfo failed for {host}). "
                "The host must publish a live public tunnel URL."
            ) from exc
        raise ConnectError(
            f"Cannot reach that computer over the internet ({exc})."
        ) from exc

    try:
        handshake_host = host if port == 443 else f"{host}:{port}"
        client_handshake(sock, host=handshake_host, path=path or "/")
        send_text(
            sock,
            dumps({"type": "auth", "session_id": sid, "password": pw}),
            masked=True,
        )
        reply = loads(recv_text(sock))
    except WebSocketError as exc:
        try:
            sock.close()
        except OSError:
            pass
        raise ConnectError(
            f"Cannot reach that computer over the internet (websocket: {exc})."
        ) from exc
    except json.JSONDecodeError as exc:
        try:
            sock.close()
        except OSError:
            pass
        raise ConnectError("Host replied with an invalid message.") from exc

    if reply.get("type") == "error":
        try:
            sock.close()
        except OSError:
            pass
        err = reply.get("error") or "auth failed"
        raise AuthError("Wrong session ID or password." if err == "bad_password" else str(err))
    if reply.get("type") != "ok":
        try:
            sock.close()
        except OSError:
            pass
        raise ConnectError(f"Unexpected host reply: {reply!r}")

    return ViewerSession(
        session_id=sid,
        wss=wss,
        hostname=host,
        sock=sock,
        ok=reply,
    )


def join(
    session_id: str,
    password: str,
    *,
    origin: str | None = None,
    timeout: float = 20.0,
) -> ViewerSession:
    sid = normalize_session_id(session_id)
    pw = normalize_password(password)
    if not sid:
        raise SessionNotPublished("Enter the session ID from the host.")
    if not pw:
        raise AuthError("Enter the password from the host.")

    kwargs = {}
    if origin:
        kwargs["origin"] = origin
    lookup_kwargs = dict(kwargs)
    announcement = directory.lookup_until_ready(sid, attempts=30, delay=0.5, **lookup_kwargs)
    return connect_public_wss(announcement.wss, sid, pw, timeout=timeout)


def ping(session: ViewerSession) -> dict:
    send_text(session.sock, dumps({"type": "ping"}), masked=True)  # type: ignore[arg-type]
    return loads(recv_text(session.sock))  # type: ignore[arg-type]


def echo(session: ViewerSession, data: str) -> dict:
    send_text(session.sock, dumps({"type": "echo", "data": data}), masked=True)  # type: ignore[arg-type]
    return loads(recv_text(session.sock))  # type: ignore[arg-type]


def close(session: ViewerSession) -> None:
    try:
        session.sock.close()  # type: ignore[union-attr]
    except Exception:
        pass
