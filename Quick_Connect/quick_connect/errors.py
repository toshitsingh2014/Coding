"""User-facing errors. Never connect using a guessed or LAN address."""


class QuickConnectError(Exception):
    """Base error with a viewer-safe message."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class SessionNotPublished(QuickConnectError):
    """ntfy topic empty, stale, or missing a valid public wss URL."""


class InvalidPublicHost(QuickConnectError):
    """Looked-up host is placeholder, private, LAN, or otherwise unusable."""


class DnsResolutionError(QuickConnectError):
    """Hostname did not resolve to a public internet address."""


class TunnelError(QuickConnectError):
    """cloudflared did not produce a usable public URL."""


class AuthError(QuickConnectError):
    """Session ID / password rejected by the host."""


class ConnectError(QuickConnectError):
    """WebSocket connection to a validated public host failed."""
