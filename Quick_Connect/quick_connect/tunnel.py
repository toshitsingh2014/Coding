"""Start a Cloudflare quick tunnel and extract a real public hostname."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from urllib.parse import urlparse

from .dnsutil import require_public_ips, wait_until_resolves
from .errors import TunnelError
from .netguard import canonical_wss

URL_RE = re.compile(
    r"https://([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.trycloudflare\.com)",
    re.IGNORECASE,
)

DOWNLOADS = {
    "win": "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe",
    "linux": "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64",
    "darwin": "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-amd64.tgz",
}


def _tools_dir() -> Path:
    env = os.environ.get("QUICK_CONNECT_TOOLS")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / "tools"


def _binary_name() -> str:
    return "cloudflared.exe" if os.name == "nt" else "cloudflared"


def find_cloudflared() -> str | None:
    env = os.environ.get("QUICK_CONNECT_CLOUDFLARED")
    if env and Path(env).is_file():
        return env
    bundled = _tools_dir() / _binary_name()
    if bundled.is_file():
        return str(bundled)
    found = shutil.which("cloudflared")
    return found


def ensure_cloudflared() -> str:
    existing = find_cloudflared()
    if existing:
        return existing
    tools = _tools_dir()
    tools.mkdir(parents=True, exist_ok=True)
    dest = tools / _binary_name()
    key = "win" if os.name == "nt" else ("darwin" if sys.platform == "darwin" else "linux")
    url = DOWNLOADS[key]
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    try:
        with urllib.request.urlopen(url, timeout=60) as resp, tmp.open("wb") as fh:
            shutil.copyfileobj(resp, fh)
        tmp.replace(dest)
        dest.chmod(dest.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    except Exception as exc:
        raise TunnelError(
            "cloudflared is not installed and could not be downloaded. "
            f"Place {_binary_name()} in {tools}."
        ) from exc
    return str(dest)


def parse_trycloudflare_url(text: str) -> str | None:
    """Return https://<real>.trycloudflare.com or None. Never a placeholder."""
    if not text:
        return None
    if "…" in text or "..." in text:
        # Still search; skip matches that include placeholder markers.
        pass
    for match in URL_RE.finditer(text):
        host = match.group(1).lower()
        if "..." in host or "…" in host:
            continue
        if host in {
            "trycloudflare.com",
            "www.trycloudflare.com",
            "example.trycloudflare.com",
        }:
            continue
        if host.startswith("example.") or host.startswith("your-"):
            continue
        labels = host.split(".")
        if len(labels) < 3:
            continue
        return f"https://{host}"
    return None


class CloudflareTunnel:
    def __init__(self, local_url: str) -> None:
        self.local_url = local_url
        self.proc: subprocess.Popen[str] | None = None
        self.public_https: str | None = None
        self.public_wss: str | None = None
        self._log: list[str] = []
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._error: str | None = None

    def start(self, *, wait_dns: bool = True, timeout: float = 60.0) -> str:
        binary = ensure_cloudflared()
        args = [
            binary,
            "tunnel",
            "--no-autoupdate",
            "--url",
            self.local_url,
        ]
        self.proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        threading.Thread(target=self._pump, daemon=True).start()
        if not self._ready.wait(timeout):
            self.stop()
            raise TunnelError(
                "cloudflared did not print a public trycloudflare.com URL in time."
            )
        if self._error:
            self.stop()
            raise TunnelError(self._error)
        assert self.public_https
        host = self.public_https.split("://", 1)[1].split("/", 1)[0]
        if wait_dns:
            wait_until_resolves(host)
        self.public_wss = canonical_wss(self.public_https)
        return self.public_wss

    def _pump(self) -> None:
        assert self.proc is not None
        stream = self.proc.stdout
        if stream is None:
            self._error = "cloudflared produced no output."
            self._ready.set()
            return
        for line in stream:
            with self._lock:
                self._log.append(line.rstrip())
            url = parse_trycloudflare_url(line)
            if url and not self.public_https:
                self.public_https = url
                self._ready.set()
            if self.proc.poll() is not None and not self.public_https:
                self._error = "cloudflared exited before publishing a tunnel URL."
                self._ready.set()
                return
        if not self.public_https:
            self._error = "cloudflared closed without a public URL."
            self._ready.set()

    def log_text(self) -> str:
        with self._lock:
            return "\n".join(self._log[-80:])

    def stop(self) -> None:
        proc = self.proc
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        self.proc = None


LHR_RE = re.compile(r"https://([a-z0-9.-]+\.lhr\.life)", re.IGNORECASE)


def parse_lhr_url(text: str) -> str | None:
    if not text or "…" in text:
        return None
    match = LHR_RE.search(text)
    if not match:
        return None
    host = match.group(1).lower()
    if host.startswith("example.") or "..." in host:
        return None
    return f"https://{host}"


class SshInternetTunnel:
    """Public HTTPS/WSS tunnel via localhost.run (TLS-terminated, DNS works).

    Used when a Cloudflare quick tunnel hostname never gets a public DNS record
    (common from some cloud IPs). The viewer still only types a session ID.
    """

    def __init__(self, local_url: str) -> None:
        self.local_url = local_url
        self.proc: subprocess.Popen[str] | None = None
        self.public_https: str | None = None
        self.public_wss: str | None = None
        self._log: list[str] = []
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._error: str | None = None

    def start(self, *, wait_dns: bool = True, timeout: float = 40.0) -> str:
        ssh = shutil.which("ssh")
        if not ssh:
            raise TunnelError("ssh is not available for the public internet fallback tunnel.")
        parsed = urlparse(self.local_url)
        port = parsed.port
        if not port:
            raise TunnelError("Local session port is missing.")
        known = Path(os.environ.get("QUICK_CONNECT_SSH_KNOWN_HOSTS", str(_tools_dir() / "ssh_known_hosts")))
        known.parent.mkdir(parents=True, exist_ok=True)
        args = [
            ssh,
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            f"UserKnownHostsFile={known}",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ServerAliveInterval=30",
            "-T",
            "-R",
            f"80:127.0.0.1:{port}",
            "nokey@localhost.run",
        ]
        self.proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        threading.Thread(target=self._pump, daemon=True).start()
        if not self._ready.wait(timeout):
            self.stop()
            raise TunnelError("Public SSH tunnel did not print a hostname in time.")
        if self._error:
            self.stop()
            raise TunnelError(self._error)
        assert self.public_https
        host = self.public_https.split("://", 1)[1].split("/", 1)[0]
        if wait_dns:
            require_public_ips(host)
        self.public_wss = canonical_wss(self.public_https)
        return self.public_wss

    def _pump(self) -> None:
        assert self.proc is not None
        stream = self.proc.stdout
        if stream is None:
            self._error = "ssh tunnel produced no output."
            self._ready.set()
            return
        for line in stream:
            with self._lock:
                self._log.append(line.rstrip())
            url = parse_lhr_url(line)
            if url and not self.public_https:
                self.public_https = url
                self._ready.set()
            if self.proc.poll() is not None and not self.public_https:
                self._error = "ssh tunnel exited before publishing a URL."
                self._ready.set()
                return
        if not self.public_https:
            self._error = "ssh tunnel closed without a public URL."
            self._ready.set()

    def stop(self) -> None:
        proc = self.proc
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        self.proc = None


def open_public_tunnel(local_url: str, status=lambda _m: None, *, wait_dns: bool = True):
    """Cloudflare first; if its hostname is not a live public DNS name, SSH fallback."""
    preferred = os.environ.get("QUICK_CONNECT_TUNNEL", "auto").strip().lower()
    errors: list[str] = []
    if preferred in {"auto", "cloudflare", "cf"}:
        tunnel = CloudflareTunnel(local_url)
        try:
            status("Opening a public Cloudflare tunnel…")
            wss = tunnel.start(wait_dns=wait_dns)
            return tunnel, wss
        except Exception as exc:
            errors.append(f"cloudflare: {exc}")
            tunnel.stop()
            if preferred in {"cloudflare", "cf"}:
                raise
            status("Cloudflare hostname is not a live public DNS name; using a public SSH tunnel…")
    if preferred in {"auto", "ssh", "localhost.run", "lhr"}:
        tunnel = SshInternetTunnel(local_url)
        try:
            status("Opening a public internet tunnel…")
            wss = tunnel.start(wait_dns=True)
            return tunnel, wss
        except Exception as exc:
            errors.append(f"ssh: {exc}")
            tunnel.stop()
    raise TunnelError(
        "Could not open a public internet tunnel with a resolvable hostname. "
        + " ".join(errors)
    )


def wait_for_url_in_text(chunks: list[str], timeout: float = 1.0) -> str | None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        url = parse_trycloudflare_url("\n".join(chunks))
        if url:
            return url
        time.sleep(0.05)
    return parse_trycloudflare_url("\n".join(chunks))
