"""Local websocket auth/echo — not an internet path (LAN is rejected there)."""

import asyncio
import json
import unittest

import websockets

from quick_connect.protocol import Credentials, dumps
from quick_connect.server import HostSession


class LocalProtocolTests(unittest.TestCase):
    def test_auth_and_echo_three_times(self):
        for attempt in range(1, 4):
            with self.subTest(attempt=attempt):
                creds = Credentials.generate()
                host = HostSession(creds=creds)
                host.start(internet=False)
                try:
                    self.assertGreater(host.local_port, 0)
                    asyncio.run(self._talk(host.local_port, creds.session_id, creds.password))
                finally:
                    host.stop()

    async def _talk(self, port: int, session_id: str, password: str) -> None:
        uri = f"ws://127.0.0.1:{port}/"
        async with websockets.connect(uri, open_timeout=10) as ws:
            await ws.send(
                dumps({"type": "auth", "session_id": session_id, "password": password})
            )
            ok = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            self.assertEqual(ok.get("type"), "ok")
            await ws.send(dumps({"type": "echo", "data": "ping-local"}))
            echo = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            self.assertEqual(echo.get("type"), "echo")
            self.assertEqual(echo.get("data"), "ping-local")


if __name__ == "__main__":
    unittest.main()
