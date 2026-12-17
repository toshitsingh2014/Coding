"""Host: local websocket + Cloudflare tunnel + ntfy publish."""

from __future__ import annotations

import asyncio
import threading
from typing import Callable

import websockets
from websockets.asyncio.server import Server, ServerConnection

from . import directory
from .dnsutil import require_public_ips
from .errors import TunnelError
from .netguard import canonical_wss, parse_public_wss
from .protocol import Credentials, dumps, loads, normalize_password, normalize_session_id
from .tunnel import open_public_tunnel

StatusFn = Callable[[str], None]


class HostSession:
    def __init__(self, creds: Credentials | None = None, status: StatusFn | None = None) -> None:
        self.creds = creds or Credentials.generate()
        self.status = status or (lambda _m: None)
        self.loop: asyncio.AbstractEventLoop | None = None
        self.thread: threading.Thread | None = None
        self.ws_server: Server | None = None
        self.tunnel: CloudflareTunnel | None = None
        self.alive = False
        self.ready = threading.Event()
        self._aio_stop: asyncio.Event | None = None
        self.public_wss: str | None = None
        self.local_port = 0
        self._start_error: BaseException | None = None
        self._viewers = 0

    def start(self, *, wait_dns: bool = True, internet: bool = True) -> str:
        self.alive = True
        self.ready.clear()
        self._start_error = None
        self._internet = internet
        self.thread = threading.Thread(
            target=self._run_loop, args=(wait_dns,), daemon=True, name="qc-host"
        )
        self.thread.start()
        if not self.ready.wait(180):
            self.stop()
            raise TunnelError("Host did not become ready (tunnel/directory timeout).")
        if self._start_error:
            err = self._start_error
            self.stop()
            raise TunnelError(str(err)) from err
        if getattr(self, "_internet", True):
            if not self.public_wss:
                self.stop()
                raise TunnelError("Host became ready without a public wss URL.")
            return self.public_wss
        return f"ws://127.0.0.1:{self.local_port}/"

    def _run_loop(self, wait_dns: bool) -> None:
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._main(wait_dns))
        finally:
            try:
                self.loop.run_until_complete(self.loop.shutdown_asyncgens())
            except Exception:
                pass
            self.loop.close()

    async def _main(self, wait_dns: bool) -> None:
        self._aio_stop = asyncio.Event()
        try:
            await self._async_start(wait_dns)
            self.ready.set()
            await self._aio_stop.wait()
        except Exception as exc:
            self._start_error = exc
            self.ready.set()
        finally:
            self.alive = False
            if self.ws_server is not None:
                self.ws_server.close()
                await self.ws_server.wait_closed()
            if self.tunnel:
                await asyncio.to_thread(self.tunnel.stop)

    async def _async_start(self, wait_dns: bool) -> None:
        self.status("Starting local session…")
        self.ws_server = await websockets.serve(
            self._on_viewer,
            "127.0.0.1",
            0,
            ping_interval=20,
            ping_timeout=20,
        )
        sockets = self.ws_server.sockets or []
        if not sockets:
            raise TunnelError("Local websocket server failed to bind.")
        self.local_port = int(sockets[0].getsockname()[1])
        if not getattr(self, "_internet", True):
            self.public_wss = None
            self.status("Local test server ready (not published; internet-only path unused).")
            return
        local_url = f"http://127.0.0.1:{self.local_port}"
        self.tunnel, wss = await asyncio.to_thread(
            open_public_tunnel, local_url, self.status, wait_dns=wait_dns
        )
        host, _port, _path = parse_public_wss(wss)
        await asyncio.to_thread(require_public_ips, host)
        self.public_wss = canonical_wss(wss)
        self.status("Publishing session address (session ID only — no relay URL)…")
        await asyncio.to_thread(
            directory.publish_until_visible, self.creds.session_id, self.public_wss
        )
        asyncio.create_task(self._republish_loop())
        self.status(
            f"Ready. Session ID {self.creds.session_id}. Share the ID and password only."
        )

    async def _on_viewer(self, ws: ServerConnection) -> None:
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=20)
            msg = loads(raw if isinstance(raw, str) else raw.decode("utf-8"))
        except Exception:
            await ws.close(code=1008, reason="expected auth")
            return
        if msg.get("type") != "auth":
            await ws.send(dumps({"type": "error", "error": "expected_auth"}))
            await ws.close(code=1008, reason="expected auth")
            return
        sid = normalize_session_id(str(msg.get("session_id") or ""))
        pw = normalize_password(str(msg.get("password") or ""))
        if sid != self.creds.session_id or pw != self.creds.password:
            await ws.send(dumps({"type": "error", "error": "bad_password"}))
            await ws.close(code=1008, reason="bad password")
            return
        await ws.send(
            dumps({"type": "ok", "session_id": self.creds.session_id, "mode": "internet"})
        )
        self._viewers += 1
        self.status("Viewer connected over the internet.")
        try:
            async for incoming in ws:
                try:
                    parsed = loads(incoming if isinstance(incoming, str) else incoming.decode("utf-8"))
                except Exception:
                    continue
                kind = parsed.get("type")
                if kind == "ping":
                    await ws.send(dumps({"type": "pong"}))
                elif kind == "echo":
                    await ws.send(dumps({"type": "echo", "data": parsed.get("data")}))
        finally:
            self._viewers = max(0, self._viewers - 1)

    async def _republish_loop(self) -> None:
        assert self._aio_stop is not None
        while self.alive and self.public_wss:
            try:
                await asyncio.wait_for(self._aio_stop.wait(), timeout=25)
                return
            except asyncio.TimeoutError:
                pass
            if not self.alive or not self.public_wss:
                return
            try:
                await asyncio.to_thread(directory.publish, self.creds.session_id, self.public_wss)
            except Exception as exc:
                self.status(f"Directory publish retry: {exc}")

    def stop(self) -> None:
        self.alive = False
        loop = self.loop
        stop = self._aio_stop
        if loop and stop is not None and loop.is_running():
            loop.call_soon_threadsafe(stop.set)
        if self.thread and self.thread.is_alive() and threading.current_thread() is not self.thread:
            self.thread.join(timeout=12)
        elif self.tunnel:
            self.tunnel.stop()
